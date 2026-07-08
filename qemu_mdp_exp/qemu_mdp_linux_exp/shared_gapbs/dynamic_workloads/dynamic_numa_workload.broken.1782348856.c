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
#include <errno.h>
#include <ctype.h>

#ifndef __NR_move_pages
#error "__NR_move_pages is not defined on this platform"
#endif

#define MAX_NODES 32
#define MAX_SAMPLE_PAGES 4096

static FILE *serial_fp = NULL;
static volatile uint64_t global_sink = 0;

static int node_tier[MAX_NODES];
static int distance_matrix[MAX_NODES][MAX_NODES];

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

static void init_node_tiers(void)
{
    const char *env;
    char buf[256];
    char *tok;
    int i;

    for (i = 0; i < MAX_NODES; i++) {
        node_tier[i] = 0;
    }

    env = getenv("DYN_NODE_TIERS");
    if (!env || !env[0]) {
        env = "0,0,1,2";
    }

    snprintf(buf, sizeof(buf), "%s", env);

    tok = strtok(buf, ",");
    i = 0;
    while (tok && i < MAX_NODES) {
        node_tier[i] = atoi(tok);
        tok = strtok(NULL, ",");
        i++;
    }

    serial_log("DYN_NODE_TIERS %s", env);
}

static void init_distance_matrix(void)
{
    int i, j;

    for (i = 0; i < MAX_NODES; i++) {
        for (j = 0; j < MAX_NODES; j++) {
            distance_matrix[i][j] = (i == j) ? 10 : 20;
        }
    }

    for (i = 0; i < MAX_NODES; i++) {
        char path[256];
        FILE *fp;

        snprintf(path, sizeof(path), "/sys/devices/system/node/node%d/distance", i);
        fp = fopen(path, "r");
        if (!fp) {
            continue;
        }

        j = 0;
        while (j < MAX_NODES && fscanf(fp, "%d", &distance_matrix[i][j]) == 1) {
            j++;
        }

        fclose(fp);
    }
}

static int cpu_to_node_user(int cpu)
{
    char path[256];
    DIR *dir;
    struct dirent *de;
    int node = -1;

    snprintf(path, sizeof(path), "/sys/devices/system/cpu/cpu%d", cpu);
    dir = opendir(path);
    if (!dir) {
        return -1;
    }

    while ((de = readdir(dir)) != NULL) {
        if (strncmp(de->d_name, "node", 4) == 0 && isdigit((unsigned char)de->d_name[4])) {
            node = atoi(de->d_name + 4);
            break;
        }
    }

    closedir(dir);
    return node;
}

static int pin_cpu(int cpu)
{
    cpu_set_t set;

    CPU_ZERO(&set);
    CPU_SET(cpu, &set);

    if (sched_setaffinity(0, sizeof(set), &set) != 0) {
        serial_log("DYN_WARN sched_setaffinity cpu=%d failed errno=%d", cpu, errno);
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

static void sample_locality(const char *bench,
                            const char *phase,
                            const char *point,
                            char *p,
                            size_t bytes)
{
    long page_size = sysconf(_SC_PAGESIZE);
    size_t total_pages;
    int sample_pages;
    void **pages;
    int *status;
    size_t step_pages;
    int cpu;
    int cpu_nid;
    int i;
    int rc;

    int local = 0;
    int remote = 0;
    int unknown = 0;
    int tier0 = 0;
    int tier1 = 0;
    int tier2 = 0;
    long long dist_sum = 0;
    int dist_count = 0;

    if (page_size <= 0) {
        page_size = 4096;
    }

    total_pages = bytes / (size_t)page_size;
    if (total_pages == 0) {
        return;
    }

    sample_pages = (total_pages < MAX_SAMPLE_PAGES) ? (int)total_pages : MAX_SAMPLE_PAGES;
    step_pages = total_pages / (size_t)sample_pages;
    if (step_pages == 0) {
        step_pages = 1;
    }

    pages = calloc(sample_pages, sizeof(void *));
    status = calloc(sample_pages, sizeof(int));
    if (!pages || !status) {
        free(pages);
        free(status);
        return;
    }

    for (i = 0; i < sample_pages; i++) {
        size_t page_idx = (size_t)i * step_pages;
        if (page_idx >= total_pages) {
            page_idx = total_pages - 1;
        }
        pages[i] = (void *)(p + page_idx * (size_t)page_size);
        status[i] = -1;
    }

    rc = syscall(__NR_move_pages, 0, sample_pages, pages, NULL, status, 0);

    cpu = sched_getcpu();
    cpu_nid = cpu_to_node_user(cpu);

    if (rc != 0) {
        serial_log("LOCALITY_SAMPLE_ERROR bench=%s phase=%s point=%s errno=%d",
                   bench, phase, point, errno);
        free(pages);
        free(status);
        return;
    }

    for (i = 0; i < sample_pages; i++) {
        int nid = status[i];

        if (nid < 0 || nid >= MAX_NODES) {
            unknown++;
            continue;
        }

        if (nid == cpu_nid) {
            local++;
        } else {
            remote++;
        }

        if (node_tier[nid] <= 0) {
            tier0++;
        } else if (node_tier[nid] == 1) {
            tier1++;
        } else {
            tier2++;
        }

        if (cpu_nid >= 0 && cpu_nid < MAX_NODES) {
            dist_sum += distance_matrix[cpu_nid][nid];
            dist_count++;
        }
    }

    {
        int known = local + remote;
        double local_ratio = known > 0 ? (double)local / (double)known : 0.0;
        double remote_ratio = known > 0 ? (double)remote / (double)known : 0.0;
        double avg_dist = dist_count > 0 ? (double)dist_sum / (double)dist_count : 0.0;

        serial_log("LOCALITY_SAMPLE bench=%s phase=%s point=%s cpu=%d cpu_nid=%d samples=%d local=%d remote=%d unknown=%d local_ratio=%.6f remote_ratio=%.6f avg_dist=%.6f tier0=%d tier1=%d tier2=%d",
                   bench, phase, point, cpu, cpu_nid, sample_pages,
                   local, remote, unknown,
                   local_ratio, remote_ratio, avg_dist,
                   tier0, tier1, tier2);
    }

    free(pages);
    free(status);
}

static void access_region(const char *bench,
                          const char *phase,
                          char *p,
                          size_t bytes,
                          int iters)
{
    double t0;
    doubl
    uint64_t sum
 

    size_t i;

    serial_l
 

    sample_locali

    t0 = now_sec();

    for (it = 0; it < 

            sum += (unsigned char)p[i];
            p[i
        }
    }

    t1 = now_sec();
    global_sink += sum;

    sample_locality(be

    serial_log("D
     

}

static void workload_phase_switch(size_
{
    const c
 

    char *b;

    a = alloc_region(byte
 

    prefault_region(a, bytes);
    prefault_region(b, bytes);

    access_region(bench, "A",  a, bytes, iters);



    munmap(a, bytes);
   
}

static void workload
{
    const char
    s

    char *p;

 


    access_region(bench, "small",  p, small_bytes
 
    access_region(bench

    munmap(p


static void workload_cpu_shift(size_t 
{
    const char *bench = "cpu_s
    s
 

    p = alloc_region(bytes);

    pin_cpu(cpu0
    prefault_region(p, bytes);

    pin_cpu(cp
    access_region(bench, "cpu0", p, bytes, ite

    pin_cpu(cpu1);
    access_regio

    pin_cpu(cpu0);
    access_region(ben


}

int main(int argc, char **argv)
{
    co
    size_t mb;
    int 
    int cpu0;
    int

    serial_open(
    init_node_ti
    init_distance_matr

    if (arg
        fprintf(
          
           

    }

    mode = 
    mb = (argc >= 3
    iters = (argc >=
    cpu0 = (argc >
    cpu1 = (argc >

    serial_log("D
               mode, mb, it

    if (strcmp(mode, "

    } else if (strcmp(mod
        workload_working_
    }

    } else {
        fprintf(stderr, "unknow
        return 1;
    }

  
               

    

