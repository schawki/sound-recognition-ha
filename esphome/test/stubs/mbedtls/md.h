#pragma once
#include <cstdint>
#include <cstddef>
// Host stand-in for the plain hashing API kept by Mbed TLS 4 (ESP-IDF 6); implemented with OpenSSL in host_harness.cpp.
typedef struct mbedtls_md_info_t mbedtls_md_info_t;
typedef struct mbedtls_md_context_t { void *ctx; } mbedtls_md_context_t;
enum { MBEDTLS_MD_SHA256 = 1 };
const mbedtls_md_info_t* mbedtls_md_info_from_type(int);
void mbedtls_md_init(mbedtls_md_context_t*);
void mbedtls_md_free(mbedtls_md_context_t*);
int mbedtls_md_setup(mbedtls_md_context_t*, const mbedtls_md_info_t*, int);
int mbedtls_md_starts(mbedtls_md_context_t*);
int mbedtls_md_update(mbedtls_md_context_t*, const unsigned char*, size_t);
int mbedtls_md_finish(mbedtls_md_context_t*, unsigned char*);
