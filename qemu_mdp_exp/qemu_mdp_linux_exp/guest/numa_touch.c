// Simple NUMA touch workload.
// Build:
//   gcc -O2 -pthread numa_touch.c -o numa_touch
// Run:
//   ./numa_touch 1024 20
//
// Args: MB seconds

#define _GNU_SOURCE
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

struct worker_arg {
    uint8_t *buf;
    size_t len;
    int seconds;
    int id;
};

static void *worker(void *p)
{
    struct worker_arg *a = (struct worker_arg *)p;
    size_t stride = 4096;
    uint64_t sum = 0;
    time_t end = time(NULL) + a->seconds;

    while (time(NULL) < end) {
        for (size_t i = (size_t)a->id * stride; i < a->len; i += stride * 2) {
            a->buf[i]++;
            sum += a->buf[i];
        }
    }

    printf("worker %d sum=%lu\n", a->id, (unsigned long)sum);
    return NULL;
}

int main(int argc, char **argv)
{
    size_t mb = argc > 1 ? strtoull(argv[1], NULL, 0) : 1024;
    int seconds = argc > 2 ? atoi(argv[2]) : 20;
    size_t len = mb * 1024ULL * 1024ULL;

    uint8_t *buf = NULL;
    if (posix_memalign((void **)&buf, 4096, len) != 0) {
        perror("posix_memalign");
        return 1;
    }

    for (size_t i = 0; i < len; i += 4096)
        buf[i] = (uint8_t)i;

    pthread_t t0, t1;
    struct worker_arg a0 = { buf, len, seconds, 0 };
    struct worker_arg a1 = { buf, len, seconds, 1 };

    pthread_create(&t0, NULL, worker, &a0);
    pthread_create(&t1, NULL, worker, &a1);
    pthread_join(t0, NULL);
    pthread_join(t1, NULL);

    free(buf);
    return 0;
}
