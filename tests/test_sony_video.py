"""Unit tests for sony_video metadata parsing, preflight guards, and CLI."""

import os
import struct
import tempfile
import unittest
from unittest import mock

from sony_video import cli, mp4, pipeline


def make_box(btype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), btype) + payload


def make_nrtm_meta(
    *,
    lens_model: str = "FE 50mm F1.4 GM",
    gyro_status: str = "start",
    gamma: str = "s-cinetone",
    primaries: str = "rec709",
    coding: str = "rec709",
) -> bytes:
    xml_body = (
        f'<NonRealTimeMeta xmlns="urn:schemas-professionalDisc:nonRealTimeMeta:ver.2.20">'
        f'<Lens modelName="{lens_model}"/>'
        f'<AcquisitionRecord>'
        f'<Group name="CameraUnitMetadataSet">'
        f'<Item name="CaptureGammaEquation" value="{gamma}"/>'
        f'<Item name="CaptureColorPrimaries" value="{primaries}"/>'
        f'<Item name="CodingEquations" value="{coding}"/>'
        f'</Group>'
        f'<ChangeTable name="Gyroscope"><Event frameCount="0" status="{gyro_status}"/></ChangeTable>'
        f'<ChangeTable name="Accelerometor"><Event frameCount="0" status="{gyro_status}"/></ChangeTable>'
        f'</AcquisitionRecord>'
        f'</NonRealTimeMeta>'
    ).encode("utf-8")
    hdlr = make_box(b"hdlr", b"\x00" * 8 + b"nrtm" + b"\x00" * 12)
    xml_box = make_box(b"xml ", b"\x00" * 4 + xml_body)
    return make_box(b"meta", b"\x00" * 4 + hdlr + xml_box)


def fake_probe_info(
    *,
    codec: str = "hevc",
    vid_encoder: str = "HEVC Coding",
    fmt_encoder: str = "",
    color: tuple[str, str, str] = ("bt709", "bt709", "bt709"),
    has_rtmd: bool = True,
) -> dict:
    streams = [
        {
            "codec_type": "video",
            "codec_name": codec,
            "color_primaries": color[0],
            "color_transfer": color[1],
            "color_space": color[2],
            "tags": {"encoder": vid_encoder},
        }
    ]
    if has_rtmd:
        streams.append(
            {
                "codec_type": "data",
                "codec_tag_string": "rtmd",
                "id": "0x3",
                "bit_rate": "28479680",
            }
        )
    return {"format": {"tags": {"encoder": fmt_encoder}}, "streams": streams}


class SonyVideoTests(unittest.TestCase):
    def test_nrtm_lens_info_prime_vs_zoom(self):
        self.assertEqual(
            mp4.nrtm_lens_info(make_nrtm_meta(lens_model="30mm F1.4 DC DN | Contemporary")),
            ("30mm F1.4 DC DN | Contemporary", True),
        )
        self.assertEqual(
            mp4.nrtm_lens_info(make_nrtm_meta(lens_model="FE 24-70mm F2.8 GM II")),
            ("FE 24-70mm F2.8 GM II", False),
        )
        self.assertEqual(mp4.nrtm_lens_info(make_nrtm_meta(lens_model="")), ("", False))

    def test_nrtm_expects_imu(self):
        self.assertTrue(mp4.nrtm_expects_imu(make_nrtm_meta(gyro_status="start")))
        self.assertFalse(mp4.nrtm_expects_imu(make_nrtm_meta(gyro_status="none")))

    def test_copy_nrtm_roundtrip_and_idempotency(self):
        meta = make_nrtm_meta()
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.mp4")
            dst = os.path.join(tmp, "dst.mp4")
            with open(src, "wb") as f:
                f.write(make_box(b"ftyp", b"XAVC") + meta)
            with open(dst, "wb") as f:
                f.write(make_box(b"ftyp", b"isom") + make_box(b"mdat", b"1234"))

            mp4.copy_nrtm(src, dst)
            self.assertEqual(mp4.find_nrtm_meta(dst), meta)
            size_after_first = os.path.getsize(dst)
            mp4.copy_nrtm(src, dst)
            self.assertEqual(os.path.getsize(dst), size_after_first)

    def test_analyze_source_policies(self):
        with tempfile.TemporaryDirectory() as tmp:
            prime_no_imu = os.path.join(tmp, "120_prime.mp4")
            zoom_no_imu = os.path.join(tmp, "120_zoom.mp4")
            with open(prime_no_imu, "wb") as f:
                f.write(make_nrtm_meta(lens_model="30mm F1.4", gyro_status="none"))
            with open(zoom_no_imu, "wb") as f:
                f.write(make_nrtm_meta(lens_model="FE 24-70mm F2.8 GM", gyro_status="none"))

            # Already transcoded raises exit code 2 unless allow_transcoded=True.
            with mock.patch("sony_video.mp4.probe_media", return_value=fake_probe_info(codec="av1")):
                with self.assertRaises(mp4.PreflightError) as ctx:
                    mp4.analyze_source(prime_no_imu)
                self.assertEqual(ctx.exception.exit_code, 2)

            # S-Log3 inside nrtm XML rejected even if container tags say bt709.
            slog_file = os.path.join(tmp, "slog3.mp4")
            with open(slog_file, "wb") as f:
                f.write(make_nrtm_meta(gamma="s-log3", primaries="s-gamut3"))
            with mock.patch("sony_video.mp4.probe_media", return_value=fake_probe_info()):
                with self.assertRaises(mp4.PreflightError) as ctx:
                    mp4.analyze_source(slog_file)
                self.assertEqual(ctx.exception.exit_code, 1)

            # No-IMU + prime requires explicit --drop-rtmd or --keep-rtmd.
            with mock.patch("sony_video.mp4.probe_media", return_value=fake_probe_info()):
                with self.assertRaises(mp4.PreflightError):
                    mp4.analyze_source(prime_no_imu)
                self.assertEqual(mp4.analyze_source(prime_no_imu, drop_rtmd=True).rtmd_action, "drop")
                self.assertEqual(mp4.analyze_source(prime_no_imu, keep_rtmd=True).rtmd_action, "keep")

            # No-IMU + zoom keeps rtmd even if --drop-rtmd is passed, and notifies via warn_cb.
            notes: list[str] = []
            with mock.patch("sony_video.mp4.probe_media", return_value=fake_probe_info()):
                res = mp4.analyze_source(zoom_no_imu, drop_rtmd=True, warn_cb=notes.append)
                self.assertEqual(res.rtmd_action, "keep")
                self.assertTrue(any("not detected as prime" in n for n in notes))

            # IMU present refuses --drop-rtmd.
            imu_file = os.path.join(tmp, "60_imu.mp4")
            with open(imu_file, "wb") as f:
                f.write(make_nrtm_meta(lens_model="FE 50mm F1.4 GM", gyro_status="start"))
            with mock.patch("sony_video.mp4.probe_media", return_value=fake_probe_info()):
                with self.assertRaises(mp4.PreflightError):
                    mp4.analyze_source(imu_file, drop_rtmd=True)

    def test_cli_parser_options(self):
        parser = cli.build_parser()
        args = parser.parse_args(["batch", "--skip-transcoded", "--drop-rtmd", "4k120", "out", "a.MP4"])
        self.assertEqual(args.command, "batch")
        self.assertEqual(args.preset, "4k120")
        self.assertTrue(args.skip_transcoded)
        self.assertTrue(args.drop_rtmd)
        self.assertEqual(pipeline.default_output_path("samples/4k60.MP4"), "samples/4k60.av1.mp4")

    def test_progress_and_duration_formatting(self):
        self.assertEqual(pipeline.format_duration(None), "--:--")
        self.assertEqual(pipeline.format_duration(65.4), "01:05")
        self.assertEqual(pipeline.format_duration(3661), "1:01:01")
        self.assertEqual(mp4.video_frame_count({"streams": [{"codec_type": "video", "nb_frames": "720"}]}), 720)
        line = pipeline.format_progress_line(
            label="4k60",
            filename="4k60.MP4",
            frame=120,
            file_frames=240,
            fps=12.0,
            file_elapsed=10.0,
        )
        self.assertIn("[4k60] 4k60.MP4:  50.0% (120/240 @ 12.0 fps, ETA 00:10)", line)
        batch = pipeline.BatchProgress(
            file_index=2,
            file_total=3,
            completed_frames=240,
            total_frames=960,
            start_time=0.0,
        )
        with mock.patch("sony_video.pipeline.time.monotonic", return_value=24.0):
            bline = pipeline.format_progress_line(
                label="4k120",
                filename="4k120.MP4",
                frame=240,
                file_frames=720,
                fps=20.0,
                file_elapsed=12.0,
                batch=batch,
            )
        self.assertIn("[2/3 |  50.0% total | ETA 00:24]", bline)
        self.assertIn("4k120.MP4:  33.3% (240/720 @ 20.0 fps, file ETA 00:24)", bline)
        self.assertNotIn("saved", bline)

        batch_with_data = pipeline.BatchProgress(
            file_index=2,
            file_total=3,
            completed_frames=240,
            total_frames=960,
            start_time=0.0,
            completed_src_bytes=200_000_000,
            completed_dst_bytes=40_000_000,
            total_src_bytes=500_000_000,
        )
        with mock.patch("sony_video.pipeline.time.monotonic", return_value=24.0):
            sline = pipeline.format_progress_line(
                label="4k120",
                filename="4k120.MP4",
                frame=240,
                file_frames=720,
                fps=20.0,
                file_elapsed=12.0,
                batch=batch_with_data,
            )
        self.assertIn("saved 160.0 MB (~400.0 MB est, 80.0%)", sline)
        self.assertEqual(pipeline.format_bytes(1_500_000_000), "1.50 GB")


if __name__ == "__main__":
    unittest.main()
