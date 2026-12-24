/* Relocatable CLI entry point for the standalone macOS application. */
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#if defined(__arm64__)
#define AR_ARCH "arm64"
#else
#define AR_ARCH "x86_64"
#endif

int main(int argc, char **argv) {
    char raw[PATH_MAX], resolved[PATH_MAX], python[PATH_MAX];
    uint32_t size = sizeof(raw);
    if (_NSGetExecutablePath(raw, &size) || !realpath(raw, resolved)) return 1;
    int len = snprintf(python, sizeof(python), "%s/../Resources/Runtime/" AR_ARCH "/bin/python3", dirname(resolved));
    if (len <= 0 || len >= (int)sizeof(python)) return 1;
    char **args = calloc((size_t)argc + 6, sizeof(char *));
    if (!args) return 1;
    args[0] = python;
    args[1] = "-I";
    args[2] = "-B";
    args[3] = "-m";
    args[4] = "agentreview.standalone";
    args[5] = "cli";
    for (int i = 1; i < argc; i++) args[i+5] = argv[i];
    execv(python, args);
    perror("AgentReview backend");
    return 1;
}
