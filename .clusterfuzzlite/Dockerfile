FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:16f13dd66aec0bc6bfd80ede8a523f14d641c5e6dbb36f9ba4e7113d75122ab2


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
