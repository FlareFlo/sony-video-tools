function 4k120 --description "Transcode Sony 4k120 video to 10-bit AV1 (CRF 34) while preserving rtmd and nrtm metadata"
    _sony_transcode --label 4k120 --crf 34 $argv
end
