# uv is only needed to export the hash-pinned runtime requirements from
# uv.lock at build time (see build.sh), so just its static binary is copied
# out of this stage.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:be0166607ec9ef59ed41f4e5d6f47be3eba59ff26660f13881c39058bcaf680b

COPY --from=uv /uv /usr/local/bin/uv

COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
