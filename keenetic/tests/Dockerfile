# Entware as on a Keenetic, for tests/test_keenetic.py: busybox (ash, logger, sleep...; it has
# no flock, which is a package of its own), flock, jq and curl from bin.entware.net, installed
# with Entware's own opkg into /opt. Python comes from Debian and only runs the tests and the
# stand-in RCI; the publisher runs under Entware's busybox with Entware's tools.
#
#   keenetic/tests/entware.sh            builds this image and runs the tests in it
FROM debian:stable-slim
RUN apt-get update \
	&& apt-get install -y --no-install-recommends python3 wget ca-certificates \
	&& rm -rf /var/lib/apt/lists/*
# The Entware architecture for this machine's: aarch64 for arm64 Keenetic models (and Apple
# silicon), x64 for amd64 (CI). The MIPS builds of most Keenetic models do not run here.
RUN set -e; \
	case "$(uname -m)" in \
		aarch64) ARCH=aarch64-k3.10 ;; \
		x86_64) ARCH=x64-k3.2 ;; \
		*) echo "no Entware build for $(uname -m)"; exit 1 ;; \
	esac; \
	mkdir -p /opt/bin /opt/etc /opt/lib/opkg /opt/tmp /opt/var/lock; \
	wget -q "http://bin.entware.net/$ARCH/installer/opkg" -O /opt/bin/opkg; \
	chmod 755 /opt/bin/opkg; \
	wget -q "http://bin.entware.net/$ARCH/installer/opkg.conf" -O /opt/etc/opkg.conf; \
	/opt/bin/opkg update; \
	/opt/bin/opkg install entware-opt busybox jq curl flock; \
	/opt/bin/busybox | head -n 1; /opt/bin/jq --version; /opt/bin/curl --version | head -n 1
# Entware first, as in the Entware shell of a Keenetic.
ENV PATH=/opt/bin:/opt/sbin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
