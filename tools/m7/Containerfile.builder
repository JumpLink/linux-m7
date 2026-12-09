# Builder for the M7 kernel and its ARM helpers (localhost/m7-kernel-builder:gcc16).
# Fedora's cross compiler has no C library; the helpers link with -nostdlib.
# mkbootimg is not here: build.sh packs the boot image on the host.
#
#   podman build -t localhost/m7-kernel-builder:gcc16 -f tools/m7/Containerfile.builder tools/m7
FROM docker.io/library/fedora:45

RUN dnf -y install gcc-arm-linux-gnu binutils-arm-linux-gnu gcc make bc flex \
      bison perl python3 openssl openssl-devel elfutils-libelf-devel cpio gzip \
      xz zstd kmod git diffutils findutils rsync dtc which \
 && dnf clean all
