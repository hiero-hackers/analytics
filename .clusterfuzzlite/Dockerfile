FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:a7d264f69c3de7d5d82503d99e3007502c01fac2151c8e2b207d52375dd30136


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
