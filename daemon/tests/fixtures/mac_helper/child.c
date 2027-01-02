/* Stands for tmux: says how it was started, which signals reach it, and ends when told. */
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

static void report(int sig) {
    char c = sig == SIGTERM ? 'T' : sig == SIGINT ? 'I' : 'H';
    if (write(STDOUT_FILENO, &c, 1) != 1) _exit(3);
}

int main(int argc, char **argv) {
    if (getenv("FAST_EXIT")) return 13;
    alarm(10);
    if (getenv("NO_HANDLER")) {
        puts("here");
        fflush(stdout);
        for (;;) pause();
    }
    struct sigaction action = {.sa_handler = report, .sa_flags = SA_RESTART};
    sigemptyset(&action.sa_mask);
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGHUP, &action, NULL);
    printf("%ld", (long)getppid());
    for (int i = 0; i < argc; i++) printf(" %s", argv[i]);
    puts("");
    fflush(stdout);
    return getchar() == 'x' ? 17 : 3;
}
