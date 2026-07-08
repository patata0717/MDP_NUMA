#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <stdarg.h>
#include <time.h>
#include <unistd.h>
#include <sched.h>
#include <sys/mman.h>

static FILE *serial_fp = NULL;
static volatile uint64_t global_sink = 0;

static double now_sec(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1000000000.0;
}

static void serial_open(void)
{
    serial_fp = fopen("/dev/ttyS0", "a");
}

static void serial_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vprintf(fmt, ap);
    printf("\n");
    fflush(stdout);
    va_end(ap);

    if (serial_fp) {
        va_start(ap, fmt);
        vfprintf(serial_fp, fmt, ap);
        fprintf(serial_fp, "\n");
        fflush(serial_fp);
        va_end(ap);
    }
}

static int pin_cpu(int cpu)
{
    cpu_set_t set;

    CPU_ZERO(&set);
    CPU_SET(cpu, &set);

    if (sched_setaffinity(0, sizeof(set), &set) != 0) {
        serial_log("DYN_WARN sched_setaffinity cpu=%d failed", cpu);
        return -1;
    }

    serial_log("DYN_CPU_PIN cpu=%d", cpu);
    return 0;
}

static char *alloc_region(size_t bytes)
{
    char *p;

    p = mmap(NULL, bytes, PROT_READ | PROT_WRITE,
             MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);

    if (p == MAP_FAILED) {
        perror("mmap");
        exit(1);
    }

    return p;
}

static void prefault_region(char *p, size_t bytes)
{
    size_t page = 4096;
    size_t i;

    for (i = 0; i < bytes; i += page) {
        p[i] = (char)(i & 0xff);
    }
}

static void access_region(const char *bench,
                          const char *phase,
                          char *p,
                          size_t bytes,
                          int iters)
{
    double t0;
    double t1;
    uint64_t sum = 0;
    size_t stride = 64;
    int it;
    size_t i;

    serial_log("DYN_PHASE_START bench=%s phase=%s bytes=%zu iters=%d",
               bench, phase, bytes, iters);

    t0 = now_sec();

    for (it = 0; it < iters; it++) {
        for (i = 0; i < bytes; i += stride) {
            sum += (unsigned char)p[i];
            p[i] = (char)(p[i] + 1);
        }
    }

    t1 = now_sec();
    global_sink += sum;

    serial_log("DYN_PHASE_END bench=%s phase=%s elapsed_sec=%.6f sink=%llu",
               bench, phase, t1 - t0,
               (unsigned long long)global_sink);
}

static void workload_phase_switch(size_t mb, int iters)
{
    const char *bench = "phase_switch";
    size_t bytes = mb * 1024UL * 1024UL;
    char *a;
    char *b;

    a = alloc_region(bytes);
    b = alloc_region(bytes);

    prefault_region(a, bytes);
    prefault_region(b, bytes);

    access_region(bench, "A",  a, bytes, iters);
    access_region(bench, "B",  b, bytes, iters);
    access_region(bench, "A2", a, bytes, iters);

    munmap(a, bytes);
    munmap(b, bytes);
}

static void workload_working_set_resize(size_t mb, int iters)
{
    const char *bench = "working_set_resize";
    size_t large_bytes = mb * 1024UL * 1024UL;
    size_t small_bytes = large_bytes / 4;
    char *p;

    p = alloc_region(large_bytes);
    prefault_region(p, large_bytes);

    access_region(bench, "small",  p, small_bytes, iters);
    access_region(bench, "large",  p, large_bytes, iters);
    access_region(bench, "small2", p, small_bytes, iters);

    munmap(p, large_bytes);
}

static void workload_cpu_shift(size_t mb, int iters, int cpu0, int cpu1)
{
    const char *bench = "cpu_shift";
    size_t bytes = mb * 1024UL * 1024UL;
    char *p;

    p = alloc_region(bytes);

    pin_cpu(cpu0);
    prefault_region(p, bytes);

    pin_cpu(cpu0);
    access_region(bench, "cpu0", p, bytes, iters);

    pin_cpu(cpu1);
    access_region(bench, "cpu1", p, bytes, iters);

    pin_cpu(cpu0);
    access_region(bench, "cpu0_again", p, bytes, iters);

    munmap(p, bytes);
}

int main(int argc, char **argv)
{
    const char *mode;
    size_t mb;
    int iters;
    int cpu0;
    int cpu1;

    serial_open();

    if (argc < 2) {
        fprintf(stderr,
                "usage: %s <phase_switch|working_set_resize|cpu_shift> [mb] [iters] [cpu0] [cpu1]\n",
                argv[0]);
        return 1;
    }

    mode = argv[1];
    mb = (argc >= 3) ? strtoull(argv[2], NULL, 0) : 1024;
    iters = (argc >= 4) ? atoi(argv[3]) : 8;
    cpu0 = (argc >= 5) ? atoi(argv[4]) : 0;
    cpu1 = (argc >= 6) ? atoi(argv[5]) : 2;

    serial_log("DYN_WORKLOAD_BEGIN mode=%s mb=%zu iters=%d cpu0=%d cpu1=%d",
               mode, mb, iters, cpu0, cpu1);

    if (strcmp(mode, "phase_switch") == 0) {
        workload_phase_switch(mb, iters);
    } else if (strcmp(mode, "working_set_resize") == 0) {
        workload_working_set_resize(mb, iters);
    } else if (strcmp(mode, "cpu_shift") == 0) {
        workload_cpu_shift(mb, iters, cpu0, cpu1);
    } else {
        fprintf(stderr, "unknown mode: %s\n", mode);
        return 1;
    }

    serial_log("DYN_WORKLOAD_END mode=%s sink=%llu",
               mode, (unsigned long long)global_sink);

    return 0;
}
