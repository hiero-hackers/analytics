FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:135280f34fd139600eba70c005ac077991e70fee6e10f2dd546949c8ec1ef4aa


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
