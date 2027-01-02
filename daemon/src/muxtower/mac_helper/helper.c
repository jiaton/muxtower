/* muxtower helper: starts one tmux server, stays its parent and ends with it. Exactly two arguments: the absolute
 * path of tmux and the name of the server's socket. It looks at nothing else: who starts it checks the rest. */
#define _XOPEN_SOURCE 700
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>

extern char **environ;

static const int SIGNALS[] = {SIGTERM, SIGINT, SIGHUP, SIGCHLD};
#define COUNT (sizeof SIGNALS / sizeof *SIGNALS)

static void caught(int sig) { (void)sig; }

static int supervise(char *path, char *socket, const sigset_t *watched) {
    posix_spawnattr_t attr;
    sigset_t none;
    pid_t child;
    char *args[] = {path, "-D", "-L", socket, NULL};
    sigemptyset(&none);
    if (posix_spawnattr_init(&attr)) return 1;
    int error = posix_spawnattr_setsigmask(&attr, &none) ||
                posix_spawnattr_setsigdefault(&attr, watched) ||
                posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF) ||
                posix_spawn(&child, path, NULL, &attr, args, environ);
    posix_spawnattr_destroy(&attr);
    if (error) return 1;

    /* Only this loop reaps: a child that ends between waitpid and kill still has its pid. */
    for (;;) {
        int status, sig;
        pid_t done = waitpid(child, &status, WNOHANG);
        if (done == child) return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        if (done < 0 && errno != EINTR) return 1;
        if (done == 0 && !sigwait(watched, &sig) && sig != SIGCHLD) kill(child, sig);
    }
}

int main(int argc, char **argv) {
    if (argc != 3 || argv[1][0] != '/') return 2;
    size_t n = strlen(argv[2]);
    if (!n || n > 48 ||
        strspn(argv[2], "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != n) return 2;

    /* Blocked and waited for. A handler, as a signal that is ignored (so inherited, maybe) is never waited for. */
    sigset_t watched;
    sigemptyset(&watched);
    for (size_t i = 0; i < COUNT; i++) sigaddset(&watched, SIGNALS[i]);
    if (sigprocmask(SIG_BLOCK, &watched, NULL)) return 1;
    struct sigaction action = {.sa_handler = caught};
    sigemptyset(&action.sa_mask);
    for (size_t i = 0; i < COUNT; i++)
        if (sigaction(SIGNALS[i], &action, NULL)) return 1;
    return supervise(argv[1], argv[2], &watched);
}
