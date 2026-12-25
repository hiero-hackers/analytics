FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:a90e015e403ee65634d35172325978698c2547af67d04d1dc2fd92b621da8059


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
