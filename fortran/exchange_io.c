/* exchange_io.c: the few operating system calls AERMOD's exchange mode needs.
 *
 * Replies and arrays cross the exchange as raw bytes on second descriptors
 * for standard input and output, read and written whole here: gfortran
 * writes a formatted record to a pipe with a system call per value, and has
 * no portable way to duplicate a descriptor or set it to binary.
 *
 * Branching duplicates a paused AERMOD with fork(), so both copies go on
 * from the same hour. A forked child shares its open files' offsets with its
 * parent, so the child gives each file it reads hour by hour a private
 * descriptor at the same offset (axc_remap_read), and the files it writes are
 * closed and opened again in the branch's own folder.
 *
 * The same helpers as swatplus-bmi's bmi_fork.c. On Windows there is no fork
 * (branching is refused), and the descriptors are set to binary so no byte
 * is translated.
 */

#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(_WIN32)
#include <io.h>
#else
#include <limits.h>
#include <signal.h>
#include <sys/stat.h>
#include <sys/types.h>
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

/* Fork the process. Children are reaped by the system (SIGCHLD ignored), so
 * a branch that ends before its parent leaves no zombie. Returns the child's
 * pid in the parent, 0 in the child, -1 on failure (always, on Windows). */
int axc_fork(void)
{
#if defined(_WIN32)
    return -1;
#else
    signal(SIGCHLD, SIG_IGN);
    return (int)fork();
#endif
}

/* path (relative to the working folder, or absolute) as it is in a copy of
 * old_root at new_root. Returns 0 with the copy's path in out when the file
 * is inside old_root; 1 with the file's own full path when it is outside;
 * -1 if the path can't be resolved or doesn't fit. */
int axc_map_path(const char *old_root, const char *new_root, const char *path, char *out, int outlen)
{
#if defined(_WIN32)
    (void)old_root; (void)new_root; (void)path; (void)out; (void)outlen;
    return -1;
#else
    char root[PATH_MAX], full[PATH_MAX];
    size_t n;

    if (realpath(old_root, root) == NULL || realpath(path, full) == NULL)
        return -1;
    n = strlen(root);
    if (strncmp(full, root, n) == 0 && full[n] == '/') {
        if (snprintf(out, (size_t)outlen, "%s%s", new_root, full + n) >= outlen)
            return -1;
        return 0;
    }
    if (snprintf(out, (size_t)outlen, "%s", full) >= outlen)
        return -1;
    return 1;
#endif
}

/* Move to the working folder's place in the copy of old_root at new_root.
 * Returns 0 on success. */
int axc_chdir_mapped(const char *old_root, const char *new_root)
{
#if defined(_WIN32)
    (void)old_root; (void)new_root;
    return -1;
#else
    char cwd[PATH_MAX], to[PATH_MAX];

    if (getcwd(cwd, sizeof cwd) == NULL)
        return -1;
    if (axc_map_path(old_root, new_root, cwd, to, (int)sizeof to) != 0)
        return -1;
    return chdir(to);
#endif
}

/* Give fd, open for reading, a description of its own: path opened afresh,
 * at fd's offset, in fd's place. The Fortran unit on fd keeps its buffer and
 * its place in the file. Returns 0 on success. */
int axc_remap_read(int fd, const char *path)
{
#if defined(_WIN32)
    (void)fd; (void)path;
    return -1;
#else
    off_t at = lseek(fd, 0, SEEK_CUR);
    int nfd;

    if (at < 0)
        return -1;
    nfd = open(path, O_RDONLY);
    if (nfd < 0)
        return -1;
    if (lseek(nfd, at, SEEK_SET) != at || dup2(nfd, fd) < 0) {
        close(nfd);
        return -1;
    }
    close(nfd);
    return 0;
#endif
}

/* In a new branch: let go of the parent's standard output (so the parent's
 * caller sees the end of the parent's replies when it ends) and send
 * standard error to err_path. Returns 0 on success. */
int axc_detach(const char *err_path)
{
#if defined(_WIN32)
    (void)err_path;
    return -1;
#else
    int nul = open("/dev/null", O_RDWR);
    int err;

    if (nul < 0)
        return -1;
    dup2(nul, 1);
    close(nul);
    err = open(err_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (err >= 0) {
        dup2(err, 2);
        close(err);
    }
    return 0;
#endif
}

/* Open a path (a branch's named pipe) for reading, or for writing when
 * for_write is nonzero. Returns the descriptor, or -1. */
int axc_open(const char *path, int for_write)
{
#if defined(_WIN32)
    return _open(path, (for_write ? _O_WRONLY : _O_RDONLY) | _O_BINARY);
#else
    return open(path, for_write ? O_WRONLY : O_RDONLY);
#endif
}

/* Put descriptor from in place of descriptor to. Returns 0 on success. */
int axc_dup2(int from, int to)
{
#if defined(_WIN32)
    return _dup2(from, to) < 0 ? -1 : 0;
#else
    return dup2(from, to) < 0 ? -1 : 0;
#endif
}

void axc_close(int fd)
{
    if (fd < 0)
        return;
#if defined(_WIN32)
    _close(fd);
#else
    close(fd);
#endif
}

int axc_getpid(void)
{
#if defined(_WIN32)
    return -1;
#else
    return (int)getpid();
#endif
}
