/* Answers every request 50 ms after it arrives, so what is read above that is not its
 * doing. One thread, kept-alive connections. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define MOST 65536
#define DELAY_US 50000

static struct { long at; int fd; } waiting[MOST];
static unsigned head, tail;

static long now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1000000L + t.tv_nsec / 1000;
}

int main(void) {
  const char *answer = "HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok";
  int listener = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0), on = 1;
  setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &on, sizeof on);
  struct sockaddr_in here = {.sin_family = AF_INET, .sin_port = htons(18080),
                             .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
  if (bind(listener, (void *)&here, sizeof here) || listen(listener, 4096)) return 1;
  int poll = epoll_create1(0);
  struct epoll_event want = {.events = EPOLLIN, .data.fd = listener}, got[256];
  epoll_ctl(poll, EPOLL_CTL_ADD, listener, &want);
  char request[4096];
  for (;;) {
    long at = now();
    for (; head != tail && waiting[head % MOST].at <= at; head++)
      send(waiting[head % MOST].fd, answer, strlen(answer), MSG_NOSIGNAL);
    struct timespec rest = {0, head == tail ? 100000000 : (waiting[head % MOST].at - at) * 1000};
    int ready = epoll_pwait2(poll, got, 256, &rest, 0);
    for (int i = 0; i < ready; i++) {
      int fd = got[i].data.fd, made;
      if (fd == listener) {
        while ((made = accept4(listener, 0, 0, SOCK_NONBLOCK)) >= 0) {
          setsockopt(made, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
          want.data.fd = made;
          epoll_ctl(poll, EPOLL_CTL_ADD, made, &want);
        }
      } else if (recv(fd, request, sizeof request, 0) <= 0) {
        close(fd);
      } else {
        waiting[tail % MOST].at = now() + DELAY_US;
        waiting[tail++ % MOST].fd = fd;
      }
    }
  }
}
