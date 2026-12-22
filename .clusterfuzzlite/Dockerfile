FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:4b1ece46fb65c8cf16b8bcb5231bdc7b07f81f842efe9cc3fa9f451501b8e5d6


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
