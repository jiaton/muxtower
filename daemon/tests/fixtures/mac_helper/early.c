/* For the helper built with -Dposix_spawn=spawn_amid_a_signal: it is asked to end just as it starts tmux. */
#define _XOPEN_SOURCE 700
#include <signal.h>
#include <spawn.h>
#undef posix_spawn
int posix_spawn(pid_t *, const char *, const posix_spawn_file_actions_t *, const posix_spawnattr_t *, char *const[],
                char *const[]);

int spawn_amid_a_signal(pid_t *pid, const char *path, const posix_spawn_file_actions_t *actions,
                        const posix_spawnattr_t *attr, char *const argv[], char *const env[]) {
    raise(SIGTERM);
    return posix_spawn(pid, path, actions, attr, argv, env);
}
