// The APK contains two native executables. Only this launcher handles the VPN fd.
// Never exec a provider-supplied path, script, or downloaded client configuration.
#define _GNU_SOURCE
#include <errno.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/un.h>

static int receive_tun(const char *token) {
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    size_t length = strlen(token);
    if (!length || length >= sizeof(address.sun_path) - 1) return -1;
    memcpy(address.sun_path + 1, token, length);
    int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (listener < 0 ||
        bind(listener, (struct sockaddr *)&address,
             offsetof(struct sockaddr_un, sun_path) + length + 1) ||
        listen(listener, 1)) return -1;
    alarm(10);
    int control = accept4(listener, NULL, NULL, SOCK_CLOEXEC);
    if (control < 0) return -1;
    struct ucred peer;
    socklen_t size = sizeof(peer);
    if (getsockopt(control, SOL_SOCKET, SO_PEERCRED, &peer, &size) ||
        peer.uid != getuid() || peer.pid != getppid()) return -1;
    union {
        struct cmsghdr align;
        char data[CMSG_SPACE(sizeof(int))];
    } ancillary;
    char byte;
    struct iovec vec = {.iov_base = &byte, .iov_len = 1};
    struct msghdr msg = {.msg_iov = &vec, .msg_iovlen = 1,
                         .msg_control = ancillary.data, .msg_controllen = sizeof(ancillary)};
    if (recvmsg(control, &msg, 0) != 1 || (msg.msg_flags & MSG_CTRUNC)) return -1;
    struct cmsghdr *header = CMSG_FIRSTHDR(&msg);
    if (!header || header->cmsg_level != SOL_SOCKET || header->cmsg_type != SCM_RIGHTS ||
        header->cmsg_len != CMSG_LEN(sizeof(int))) return -1;
    int fd;
    memcpy(&fd, CMSG_DATA(header), sizeof(fd));
    alarm(0);
    close(control);
    close(listener);
    if (dup2(fd, 3) < 0) return -1;
    if (fd != 3) close(fd);
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 5 || prctl(PR_SET_PDEATHSIG, (unsigned long)SIGKILL, 0UL, 0UL, 0UL) < 0 ||
        getppid() != (pid_t)atol(argv[1])) return 2;
    if (strcmp(argv[4], "-") != 0 && receive_tun(argv[4]) < 0) return 3;
    execl(argv[2], argv[2], "-d", argv[3], "-f", "config.yaml", (char *)NULL);
    return 4;
}
