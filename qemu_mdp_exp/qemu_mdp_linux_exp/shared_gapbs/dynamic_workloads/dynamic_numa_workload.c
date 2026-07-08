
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
#include <sys/syscall.h>
#include <dirent.h>
#include <ctype.h>
#include <errno.h>

#define MAX_NODES 32
#define MAX_SAMPLE 2048

static FILE *serial_fp;
static volatile uint64_t global_sink;
static int node_tier[MAX_NODES];

static void logmsg(const char *fmt, ...)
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

static double now_sec(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1000000000.0;
}

static void init_tiers(void)
{
    const char *s = getenv("DYN_NODE_TIERS");
    char buf[256];
    char *tok;
    int i;

    for (i = 0; i < MAX_NODES; i++) node_tier[i] = 0;
    if (!s || !s[0]) s = "0,0,1,2";

    snprintf(buf, sizeof(buf), "%s", s);
    tok = strtok(buf, ",");
    i = 0;
    while (tok && i < MAX_NODES) {
        node_tier[i++] = atoi(tok);
        tok = strtok(NULL, ",");
    }

    logmsg("DYN_NODE_TIERS %s", s);
}

static int cpu_to_node_user(int cpu)
{
    char path[256];
    DIR *dir;
    struct dirent *de;
    int node = -1;

    snprintf(path, sizeof(path), "/sys/devices/system/cpu/cpu%d", cpu);
    dir = opendir(path);
    if (!dir) return -1;

    while ((de = readdir(dir)) != NULL) {
        if (strncmp(de->d_name, "node", 4) == 0 &&
            isdigit((unsigned char)de->d_name[4])) {
            node = atoi(de->d_name + 4);
            break;
        }
    }

    closedir(dir);
    return node;
}

static int read_distance(int cpu_nid, int mem_nid)
{
    char path[256];
    FILE *fp;
    int val = -1;
    int i;

    if (cpu_nid < 0 || mem_nid < 0) return 20;

    snprintf(path, sizeof(path), "/sys/devices/system/node/node%d/distance", cpu_nid);
    fp = fopen(path, "r");
    if (!fp) return (cpu_nid == mem_nid) ? 10 : 20;

    for (i = 0; i <= mem_nid; i++) {
        if (fscanf(fp, "%d", &val) != 1) {
            fclose(fp);
            return (cpu_nid == mem_nid) ? 10 : 20;
        }
    }

    fclose(fp);
    return val;
}

static void pin_cpu(int cpu)
{
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);

    if (sched_setaffinity(0, sizeof(set), &set) != 0) {
        logmsg("DYN_WARN sched_setaffinity cpu=%d errno=%d", cpu, errno);
    } else {
        logmsg("DYN_CPU_PIN cpu=%d", cpu);
    }
}

static char *alloc_region(size_t bytes)
{
    char *p = mmap(NULL, bytes, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) {
        perror("mmap");
        exit(1);
    }
    return p;
}

static void prefault(char *p, size_t bytes)
{
    size_t i;
    for (i = 0; i < bytes; i += 4096) p[i] = (char)i;
}

static void sample_locality(const char *bench, const char *phase,
                            const char *point, char *p, size_t bytes)
{
#ifdef __NR_move_pages
    long page_size = sysconf(_SC_PAGESIZE);
    size_t total_pages;
    int n, i, cpu, cpu_nid;
    void **pages;
    int *status;
    size_t step;
    int local = 0, remote = 0, unknown = 0;
    int tier0 = 0, tier1 = 0, tier2 = 0;
    long long dist_sum = 0;
    int dist_cnt = 0;
    int rc;

    if (page_size <= 0) page_size = 4096;
    total_pages = bytes / (size_t)page_size;
    if (total_pages == 0) return;

    n = (total_pages < MAX_SAMPLE) ? (int)total_pages : MAX_SAMPLE;
    step = total_pages / (size_t)n;
    if (step == 0) step = 1;

    pages = calloc(n, sizeof(void *));
    status = calloc(n, sizeof(int));
    if (!pages || !status) {
        free(pages);
        free(status);
        return;
    }

    for (i = 0; i < n; i++) {
        size_t page_idx = (size_t)i * step;
        if (page_idx >= total_pages) page_idx = total_pages - 1;
        pages[i] = p + page_idx * (size_t)page_size;
        status[i] = -1;
    }

    rc = syscall(__NR_move_pages, 0, n, pages, NULL, status, 0);
    cpu = sched_getcpu();
    cpu_nid = cpu_to_node_user(cpu);

    if (rc != 0) {
        logmsg("LOCALITY_SAMPLE_ERROR bench=%s phase=%s point=%s errno=%d",
               bench, phase, point, errno);
        free(pages);
        free(status);
        return;
    }

    for (i = 0; i < n; i++) {
        int nid = status[i];
        int dist;

        if (nid < 0 || nid >= MAX_NODES) {
            unknown++;
            continue;
        }

        if (nid == cpu_nid) local++;
        else remote++;

        if (node_tier[nid] <= 0) tier0++;
        else if (node_tier[nid] == 1) tier1++;
        else tier2++;

        dist = read_distance(cpu_nid, nid);
        dist_sum += dist;
        dist_cnt++;
    }

    {
        int known = local + remote;
        double local_ratio = known ? (double)local / (double)known : 0.0;
        double remote_ratio = known ? (double)remote / (double)known : 0.0;
        double avg_dist = dist_cnt ? (double)dist_sum / (double)dist_cnt : 0.0;

        logmsg("LOCALITY_SAMPLE bench=%s phase=%s point=%s cpu=%d cpu_nid=%d samples=%d local=%d remote=%d unknown=%d local_ratio=%.6f remote_ratio=%.6f avg_dist=%.6f tier0=%d tier1=%d tier2=%d",
               bench, phase, point, cpu, cpu_nid, n,
               local, remote, unknown,
               local_ratio, remote_ratio, avg_dist,
               tier0, tier1, tier2);
    }

    free(pages);
    free(status);
#else
    logmsg("LOCALITY_SAMPLE_ERROR bench=%s phase=%s point=%s no_move_pages=1",
           bench, phase, point);
#endif
}

static void access_region(const char *bench, const char *phase,
                          char *p, size_t bytes, int iters)
{
    double t0, t1;
    uint64_t sum = 0;
    size_t i;
    int it;

    logmsg("DYN_PHASE_START bench=%s phase=%s bytes=%zu iters=%d",
           bench, phase, bytes, iters);

    sample_locality(bench, phase, "before", p, bytes);

    t0 = now_sec();

    for (it = 0; it < iters; it++) {
        for (i = 0; i < bytes; i += 64) {
            sum += (unsigned char)p[i];
            p[i] = (char)(p[i] + 1);
        }
    }

    t1 = now_sec();
    global_sink += sum;

    sample_locality(bench, phase, "after", p, bytes);

    logmsg("DYN_PHASE_END bench=%s phase=%s elapsed_sec=%.6f sink=%llu",
           bench, phase, t1 - t0,
           (unsigned long long)global_sink);
}

static void workload_phase_switch(size_t mb, int iters)
{
    size_t bytes = mb * 1024UL * 1024UL;
    char *a = alloc_region(bytes);
    char *b = alloc_region(bytes);

    prefault(a, bytes);
    prefault(b, bytes);

    access_region("phase_switch", "A", a, bytes, iters);
    access_region("phase_switch", "B", b, bytes, iters);
    access_region("phase_switch", "A2", a, bytes, iters);

    munmap(a, bytes);
    munmap(b, bytes);
}

static void workload_working_set_resize(size_t mb, int iters)
{
    size_t large_bytes = mb * 1024UL * 1024UL;
    size_t small_bytes = large_bytes / 4;
    char *p = alloc_region(large_bytes);

    prefault(p, large_bytes);

    access_region("working_set_resize", "small", p, small_bytes, iters);
    access_region("working_set_resize", "large", p, large_bytes, iters);
    access_region("working_set_resize", "small2", p, small_bytes, iters);

    munmap(p, large_bytes);
}

static void workload_cpu_shift(size_t mb, int iters, int cpu0, int cpu1)
{
    size_t bytes = mb * 1024UL * 1024UL;
    char *p = alloc_region(bytes);

    pin_cpu(cpu0);
    prefault(p, bytes);

    pin_cpu(cpu0);
    access_region("cpu_shift", "cpu0", p, bytes, iters);

    pin_cpu(cpu1);
    access_region("cpu_shift", "cpu1", p, bytes, iters);

    pin_cpu(cpu0);
    access_region("cpu_shift", "cpu0_again", p, bytes, iters);

    munmap(p, bytes);
}

int main(int argc, char **argv)
{
    const char *mode;
    size_t mb;
    int iters, cpu0, cpu1;

    serial_fp = fopen("/dev/ttyS0", "a");
    init_tiers();

    if (argc < 2) {
        fprintf(stderr, "usage: %s <phase_switch|working_set_resize|cpu_shift> [mb] [iters] [cpu0] [cpu1]\n", argv[0]);
        return 1;
    }

    mode = argv[1];
    mb = (argc >= 3) ? strtoull(argv[2], NULL, 0) : 1024;
    iters = (argc >= 4) ? atoi(argv[3]) : 8;
    cpu0 = (argc >= 5) ? atoi(argv[4]) : 0;
    cpu1 = (argc >= 6) ? atoi(argv[5]) : 2;

    logmsg("DYN_WORKLOAD_BEGIN mode=%s mb=%zu iters=%d cpu0=%d cpu1=%d",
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

    logmsg("DYN_WORKLOAD_END mode=%s sink=%llu",
           mode, (unsigned long long)global_sink);

    return 0;
}
