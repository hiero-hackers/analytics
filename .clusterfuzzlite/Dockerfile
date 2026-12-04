FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:496810e9b6b45ac80906a2af3dba161307fb28ad068d4026fd00a827882a4a32


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
