/* Runs Python inside the app. All use of Python's C interface is in python_host.c. */
#pragma once
#include <stddef.h>
#include <stdint.h>

/* Call once. paths: where Python finds modules. Returns NULL, or what went wrong. */
const char *host_start(const char *home, const char *const *paths, int count);

enum { HOST_ANSWER, HOST_NOTHING, HOST_FAILED };

/* Calls a function of a Python module with one text. It gives bytes or None.
   Any thread may call this. It waits, so never from the main thread.
   The caller frees *data. */
int host_call(const char *module, const char *function, const char *text, uint8_t **data, size_t *size);
