/* exchange_io.c: the few operating system calls AERMOD's exchange mode needs.
 *
 * Replies and arrays cross the exchange as raw bytes on second descriptors
 * for standard input and output, read and written whole here: gfortran
 * writes a formatted record to a pipe with a system call per value, and has
 * no portable way to duplicate a descriptor or set it to binary.
 *
 * The same helpers as swatplus-bmi's bmi_fork.c, without branching (which
 * comes later). On Windows the descriptors are set to binary so no byte is
 * translated.
 */

#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#if defined(_WIN32)
#include <io.h>
#else
#include <unistd.h>
#endif

#if defined(_WIN32)
/* The C runtime's read and write take an unsigned count, so a long array
 * goes in pieces. */
#define AXC_CHUNK ((size_t)1 << 30)
#define axc_sys_read(fd, p, n) _read((fd), (p), (unsigned)((n) < AXC_CHUNK ? (n) : AXC_CHUNK))
#define axc_sys_write(fd, p, n) _write((fd), (p), (unsigned)((n) < AXC_CHUNK ? (n) : AXC_CHUNK))
#else
#define axc_sys_read(fd, p, n) read((fd), (p), (n))
#define axc_sys_write(fd, p, n) write((fd), (p), (n))
#endif

/* A second descriptor for standard input or output, for the arrays and the
 * replies; binary on Windows, where standard streams start as text. */
int axc_dup(int fd)
{
#if defined(_WIN32)
    int d = _dup(fd);
    if (d >= 0)
        _setmode(d, _O_BINARY);
    return d;
#else
    return dup(fd);
#endif
}

/* Read exactly n bytes, however the pipe delivers them. Returns 0, or -1
 * if the other end closed or the read failed. */
int axc_read(int fd, void *buf, size_t n)
{
    char *p = buf;

    while (n > 0) {
        long k = (long)axc_sys_read(fd, p, n);
        if (k < 0 && errno == EINTR)
            continue;
        if (k <= 0)
            return -1;
        p += k;
        n -= (size_t)k;
    }
    return 0;
}

/* Write exactly n bytes. Returns 0, or -1 if the write failed. */
int axc_write(int fd, const void *buf, size_t n)
{
    const char *p = buf;

    while (n > 0) {
        long k = (long)axc_sys_write(fd, p, n);
        if (k < 0 && errno == EINTR)
            continue;
        if (k <= 0)
            return -1;
        p += k;
        n -= (size_t)k;
    }
    return 0;
}

/* Write a reply: the n characters of line and a newline, in one write, so
 * a reply never arrives in pieces. Returns 0, or -1 if the write failed. */
int axc_write_line(int fd, const char *line, size_t n)
{
    char small[512];
    char *buf = small;
    int r;

    if (n + 1 > sizeof small) {
        buf = (char *)malloc(n + 1);
        if (buf == NULL)
            return -1;
    }
    memcpy(buf, line, n);
    buf[n] = '\n';
    r = axc_write(fd, buf, n + 1);
    if (buf != small)
        free(buf);
    return r;
}
