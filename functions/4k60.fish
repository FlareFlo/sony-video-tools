function 4k60 --description "Transcode Sony 4k60 video to 10-bit AV1 (CRF 24) while preserving rtmd and nrtm metadata"
    _sony_transcode --label 4k60 --crf 24 $argv
end
