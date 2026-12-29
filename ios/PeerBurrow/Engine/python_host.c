#include "python_host.h"
#include <Python/Python.h>
#include <stdlib.h>
#include <string.h>

/* What only iOS can do, in Platform.swift. What they return is freed here. */
extern char *ios_open_folder(const char *token);
extern void ios_close_folder(const char *path);
extern uint8_t *ios_preview(const char *path, int video, int big, size_t *size);
extern uint8_t *ios_secret(int create, size_t *size);

/* Other Python threads go on while iOS works. */

static PyObject *open_folder(PyObject *self, PyObject *args) {
    const char *token;
    if (!PyArg_ParseTuple(args, "s", &token)) return NULL;
    char *path;
    Py_BEGIN_ALLOW_THREADS
    path = ios_open_folder(token);
    Py_END_ALLOW_THREADS
    PyObject *answer = PyUnicode_DecodeFSDefault(path ? path : "");
    free(path);
    return answer;
}

static PyObject *close_folder(PyObject *self, PyObject *args) {
    const char *path;
    if (!PyArg_ParseTuple(args, "s", &path)) return NULL;
    Py_BEGIN_ALLOW_THREADS
    ios_close_folder(path);
    Py_END_ALLOW_THREADS
    Py_RETURN_NONE;
}

static PyObject *as_bytes(uint8_t *data, size_t size) {
    PyObject *answer = PyBytes_FromStringAndSize((const char *)data, data ? (Py_ssize_t)size : 0);
    free(data);
    return answer;
}

static PyObject *preview(PyObject *self, PyObject *args) {
    const char *path;
    int video, big;
    if (!PyArg_ParseTuple(args, "spp", &path, &video, &big)) return NULL;
    uint8_t *data;
    size_t size = 0;
    Py_BEGIN_ALLOW_THREADS
    data = ios_preview(path, video, big, &size);
    Py_END_ALLOW_THREADS
    return as_bytes(data, size);
}

static PyObject *secret(PyObject *self, PyObject *args) {
    int create;
    if (!PyArg_ParseTuple(args, "p", &create)) return NULL;
    uint8_t *data;
    size_t size = 0;
    Py_BEGIN_ALLOW_THREADS
    data = ios_secret(create, &size);
    Py_END_ALLOW_THREADS
    return as_bytes(data, size);
}

static PyMethodDef methods[] = {
    {"open_folder", open_folder, METH_VARARGS, "The path of a folder the person picked, or ''."},
    {"close_folder", close_folder, METH_VARARGS, "Ends the access that open_folder began."},
    {"preview", preview, METH_VARARGS, "A new JPEG of a photo or video, or b''."},
    {"secret", secret, METH_VARARGS, "The key in the Keychain, or b''. True: make it if there is none."},
    {NULL, NULL, 0, NULL},
};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_ios", NULL, -1, methods};

static PyObject *make_module(void) { return PyModule_Create(&module); }

const char *host_start(const char *home, const char *const *paths, int count) {
    PyPreConfig before;
    PyPreConfig_InitIsolatedConfig(&before);
    before.utf8_mode = 1;
    PyStatus status = Py_PreInitialize(&before);
    if (PyStatus_Exception(status)) return status.err_msg;
    PyImport_AppendInittab("_ios", make_module);

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.buffered_stdio = 0;
    config.write_bytecode = 0;
    config.install_signal_handlers = 1; /* also: a closed connection must not end the app (SIGPIPE) */
    config.module_search_paths_set = 1;
    status = PyConfig_SetBytesString(&config, &config.home, home);
    for (int i = 0; i < count && !PyStatus_Exception(status); i++) {
        wchar_t *path = Py_DecodeLocale(paths[i], NULL);
        status = path ? PyWideStringList_Append(&config.module_search_paths, path) : PyStatus_NoMemory();
        PyMem_RawFree(path);
    }
    if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) return status.err_msg ? status.err_msg : "Python did not start";
    PyEval_SaveThread(); /* from now on each call takes the lock itself */
    return NULL;
}

int host_call(const char *module, const char *function, const char *text, uint8_t **data, size_t *size) {
    int result = HOST_FAILED;
    *data = NULL;
    *size = 0;
    PyGILState_STATE lock = PyGILState_Ensure();
    PyObject *where = PyImport_ImportModule(module);
    PyObject *answer = where ? PyObject_CallMethod(where, function, "s", text) : NULL;
    if (answer == Py_None) {
        result = HOST_NOTHING;
    } else if (answer && PyBytes_Check(answer)) {
        *size = (size_t)PyBytes_GET_SIZE(answer);
        *data = malloc(*size ? *size : 1);
        if (*data) {
            memcpy(*data, PyBytes_AS_STRING(answer), *size);
            result = HOST_ANSWER;
        }
    }
    if (PyErr_Occurred()) PyErr_Print(); /* a mistake in the program, for its log */
    Py_XDECREF(answer);
    Py_XDECREF(where);
    PyGILState_Release(lock);
    return result;
}
