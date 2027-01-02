# NVIDIA's pinned image plus one script of ours; CMake starts every compiler through it.
ARG BASE
FROM ${BASE}
COPY cool-compile /usr/local/bin/cool-compile
ENV CMAKE_C_COMPILER_LAUNCHER=/usr/local/bin/cool-compile \
    CMAKE_CXX_COMPILER_LAUNCHER=/usr/local/bin/cool-compile \
    CMAKE_CUDA_COMPILER_LAUNCHER=/usr/local/bin/cool-compile
