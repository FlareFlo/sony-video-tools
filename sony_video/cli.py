"""Command-line interface for sony-video-tools."""

from __future__ import annotations

import argparse
import sys

from sony_video.pipeline import PRESETS, batch_transcode, check_tools, transcode_file


def _add_policy_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--allow-transcoded",
        action="store_true",
        help="Allow re-encoding media that already appears transcoded (av1 / Lavf/Lavc).",
    )
    parser.add_argument(
        "--allow-non-bt709",
        action="store_true",
        help="Bypass the BT.709 / S-Cinetone color & gamma guard.",
    )
    rtmd_group = parser.add_mutually_exclusive_group()
    rtmd_group.add_argument(
        "--drop-rtmd",
        action="store_true",
        help="Drop rtmd track on no-IMU + prime-lens clips (keeps nrtm XML/lens metadata).",
    )
    rtmd_group.add_argument(
        "--keep-rtmd",
        action="store_true",
        help="Keep rtmd track on no-IMU + prime-lens clips.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="sony-video",
        description="Transcode Sony camera MP4s to AV1 while preserving rtmd and nrtm metadata.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("preflight", help="Check required and optional external tools.")
    p_pre.add_argument("-q", "--quiet", action="store_true", help="Only print missing required tools.")

    p_tx = sub.add_parser("transcode", help="Transcode a single Sony MP4 file.")
    p_tx.add_argument("preset", choices=sorted(PRESETS), help="Encoding preset.")
    p_tx.add_argument("input", help="Source Sony MP4 file.")
    p_tx.add_argument("output", nargs="?", help="Output MP4 path (default: <input-stem>.av1.mp4).")
    p_tx.add_argument("--crf", type=int, help="Override preset CRF.")
    p_tx.add_argument("--svt-preset", type=int, help="Override SVT-AV1 speed preset.")
    p_tx.add_argument("-y", "--overwrite", action="store_true", help="Overwrite output if it exists.")
    _add_policy_flags(p_tx)

    p_batch = sub.add_parser("batch", help="Batch-transcode files sequentially with resume.")
    p_batch.add_argument("preset", choices=sorted(PRESETS), help="Encoding preset.")
    p_batch.add_argument("out_dir", help="Destination directory for transcoded MP4s.")
    p_batch.add_argument("files", nargs="+", help="Input MP4 files.")
    p_batch.add_argument(
        "--skip-transcoded",
        action="store_true",
        help="Skip already-transcoded inputs instead of failing them.",
    )
    _add_policy_flags(p_batch)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "preflight":
            ok, _ = check_tools(quiet=args.quiet)
            return 0 if ok else 1
        if args.command == "transcode":
            return transcode_file(
                args.preset,
                args.input,
                args.output,
                allow_transcoded=args.allow_transcoded,
                allow_non_bt709=args.allow_non_bt709,
                drop_rtmd=args.drop_rtmd,
                keep_rtmd=args.keep_rtmd,
                crf_override=args.crf,
                svt_preset_override=args.svt_preset,
                overwrite=args.overwrite,
            )
        if args.command == "batch":
            return batch_transcode(
                args.preset,
                args.out_dir,
                args.files,
                skip_transcoded=args.skip_transcoded,
                allow_transcoded=args.allow_transcoded,
                allow_non_bt709=args.allow_non_bt709,
                drop_rtmd=args.drop_rtmd,
                keep_rtmd=args.keep_rtmd,
            )
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
