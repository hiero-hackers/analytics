FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:555fd42d9373f7ca4b3dcc1f2f7c7e38b77c614ebe34a127967e08d83d7f6fae


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
