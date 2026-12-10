# SCOUTHUB OS image
#
# Built on Fedora Kinoite: a read-only, image-based KDE Plasma system with
# Btrfs, Flatpak apps and automatic A/B-style rollback (rpm-ostree).
# SCOUTHUB adds its own layer on top: Rewind, the offline Assistant,
# Diagnostics, Permission Leases, Safe Open, Focus, Project Capsules,
# Switch Check, automatic health checks and its branding.
#
# Build:   podman build -t localhost/scouthub-os:latest .
# See README.md for installing it onto an external drive.

ARG FEDORA_VERSION=45
FROM quay.io/fedora/fedora-kinoite:${FEDORA_VERSION}

ARG FEDORA_VERSION=45
ARG SCOUTHUB_VERSION=1.0
ARG IMAGE_REF=""

LABEL org.opencontainers.image.title="SCOUTHUB OS" \
      org.opencontainers.image.description="Easier to use, safer to trust, simpler to recover. Based on Fedora Kinoite." \
      org.opencontainers.image.version="${SCOUTHUB_VERSION}" \
      org.opencontainers.image.licenses="MIT" \
      containers.bootc="1" \
      ostree.bootable="1"

COPY system_files/ /
COPY build_files/ /tmp/build_files/

RUN FEDORA_VERSION=${FEDORA_VERSION} SCOUTHUB_VERSION=${SCOUTHUB_VERSION} IMAGE_REF=${IMAGE_REF} \
      bash /tmp/build_files/build.sh && \
    rm -rf /tmp/build_files && \
    ostree container commit

# Checks the image follows bootable-container rules (warnings don't fail the build)
RUN bootc container lint || true
