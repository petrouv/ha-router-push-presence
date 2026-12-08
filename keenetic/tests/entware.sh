#!/bin/sh
# Runs tests/test_keenetic.py in a container with Entware's busybox, flock, jq and curl
# (keenetic/tests/Dockerfile). Needs docker. The repository is mounted read-only.
#
# Usage: keenetic/tests/entware.sh [--rebuild]
set -e
cd "$(dirname "$0")/../.."
IMAGE=presence-keenetic-entware
if [ "$1" = --rebuild ] || ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
	docker build -t "$IMAGE" keenetic/tests
fi
# KEENETIC_ENTWARE=1 turns on the tests that need this container (class Entware).
# --init: an init that reaps the service once its start script has exited, as on a router.
exec docker run --rm --init -v "$PWD:/src:ro" -w /src -e KEENETIC_ENTWARE=1 "$IMAGE" \
	python3 -B -m unittest tests.test_keenetic -v
