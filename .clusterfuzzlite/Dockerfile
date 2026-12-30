# uv is only needed to export the hash-pinned runtime requirements from
# uv.lock at build time (see build.sh), so just its static binary is copied
# out of this stage.
FROM ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 AS uv

FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:a90e015e403ee65634d35172325978698c2547af67d04d1dc2fd92b621da8059

COPY --from=uv /uv /usr/local/bin/uv

COPY . $SRC/analytics
WORKDIR $SRC/analytics
COPY .clusterfuzzlite/build.sh $SRC/
