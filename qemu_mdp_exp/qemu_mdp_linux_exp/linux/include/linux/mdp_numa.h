#ifndef _LINUX_MDP_NUMA_H
#define _LINUX_MDP_NUMA_H

#include <linux/types.h>
#include <linux/mm.h>
#include <linux/numa.h>

#define MDP_MAX_NODES 8
#define MDP_NUMA_NR_WEIGHTS 16

extern s32 mdp_numa_weights[MDP_NUMA_NR_WEIGHTS];
extern s32 mdp_numa_idle_threshold;
extern u32 mdp_numa_min_free_q8;
extern int mdp_numa_allow_force_when_linux_idle;
extern int mdp_numa_mode;
extern int mdp_numa_trace_debug;

enum mdp_numa_mode {
	MDP_NUMA_OFF = 0,
	MDP_NUMA_SHADOW = 1,
	MDP_NUMA_FULL = 2,
};

enum mdp_numa_action {
	MDP_ACT_IDLE = 0,
	MDP_ACT_TO_NODE0 = 1,
	MDP_ACT_TO_NODE1 = 2,
	MDP_ACT_TO_NODE2 = 3,
	MDP_ACT_TO_NODE3 = 4,
};

struct mdp_numa_state {
	int nr_nodes;

	int src_nid;
	int cpu_nid;
	int linux_target_nid;

	u64 scan_to_fault_time_ns;

	u32 node_used_ratio_q8[MDP_MAX_NODES];
	u32 node_free_ratio_q8[MDP_MAX_NODES];

	u8 has_cpu[MDP_MAX_NODES];
	u8 is_memory_only[MDP_MAX_NODES];
	u8 tier_rank[MDP_MAX_NODES];

	u8 distance[MDP_MAX_NODES][MDP_MAX_NODES];
};

struct mdp_numa_decision {
	int action;
	int src_nid;
	int dst_nid;
	int valid;
	int confidence_q8;
};

void mdp_numa_note_scan_pfn(unsigned long pfn, unsigned long addr, int page_nid);
u64 mdp_numa_scan_to_fault_ns(struct folio *folio);
u64 mdp_numa_scan_to_fault_pfn_ns(unsigned long pfn);
void mdp_numa_log_scan(unsigned long addr, unsigned long pfn, int page_nid);

extern int mdp_numa_mode;

struct mdp_numa_decision mdp_numa_decide(const struct mdp_numa_state *st);
void mdp_numa_build_state(struct mdp_numa_state *st,
			  struct folio *folio,
			  int cpu_nid,
			  int linux_target_nid,
			  u64 scan_to_fault_time_ns);
bool mdp_numa_action_safe(const struct mdp_numa_state *st,
			  const struct mdp_numa_decision *dec);
void mdp_numa_log_decision(const char *where,
			   const struct mdp_numa_state *st,
			   const struct mdp_numa_decision *dec);

#endif
