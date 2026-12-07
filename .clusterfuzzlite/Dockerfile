FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:14e5e4959046013b03dd824d214812310842f5850604970781c59c7bdcb4082a


COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
