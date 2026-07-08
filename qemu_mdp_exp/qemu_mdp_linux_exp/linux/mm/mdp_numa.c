#include <linux/module.h>
#include <linux/mm.h>
#include <linux/mmzone.h>
#include <linux/vmstat.h>
#include <linux/node.h>
#include <linux/numa.h>
#include <linux/sched.h>
#include <linux/topology.h>
#include <linux/string.h>
#include <linux/math64.h>
#include <linux/mdp_numa.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/hash.h>
#include <linux/processor.h>
#include <linux/compiler.h>
#include <linux/log2.h>
#include <linux/proc_fs.h>
#include <linux/uaccess.h>
#include <linux/seq_file.h>
#include <linux/limits.h>

#define MDP_Q8 256

#define MDP_NUMA_DEFAULT_TIER 0

static int mdp_numa_tier_map[MDP_MAX_NODES];
static int mdp_numa_tier_map_valid;

static bool mdp_node_has_cpu(int nid);

static int __init mdp_numa_tiers_setup(char *str)
{
        char *p;
        char *tok;
        int nid;
        int val;

        if (!str)
                return 1;

        p = str;
        nid = 0;

        while ((tok = strsep(&p, ",")) != NULL) {
                if (nid >= MDP_MAX_NODES)
                        break;

                if (kstrtoint(tok, 0, &val))
                        return 1;

                if (val < 0)
                        val = 0;
                if (val > 3)
                        val = 3;

                mdp_numa_tier_map[nid] = val;
                nid++;
        }

        mdp_numa_tier_map_valid = 1;

        pr_info("MDP_NUMA: tier map configured for %d nodes\n", nid);
        return 1;
}
__setup("mdp_numa_tiers=", mdp_numa_tiers_setup);

int mdp_numa_trace_debug = 0;

static int __init mdp_numa_trace_debug_setup(char *str)
{
        int v;

        if (kstrtoint(str, 0, &v))
                return 1;

        mdp_numa_trace_debug = v ? 1 : 0;

        pr_info("MDP_NUMA: trace_debug=%d\n", mdp_numa_trace_debug);
        return 1;
}
__setup("mdp_numa_trace_debug=", mdp_numa_trace_debug_setup);

int mdp_numa_mode = MDP_NUMA_SHADOW;

static int __init mdp_numa_mode_setup(char *str)
{
        int mode;

        if (kstrtoint(str, 0, &mode))
                return 1;

        if (mode < MDP_NUMA_OFF || mode > MDP_NUMA_FULL)
                mode = MDP_NUMA_SHADOW;

        mdp_numa_mode = mode;

        pr_info("MDP_NUMA: boot mode=%d\n", mdp_numa_mode);
        return 1;
}
__setup("mdp_numa_mode=", mdp_numa_mode_setup);

static int mdp_tier_rank(int nid)
{
        if (nid < 0 || nid >= MDP_MAX_NODES)
                return MDP_NUMA_DEFAULT_TIER;

        if (mdp_numa_tier_map_valid)
                return mdp_numa_tier_map[nid];

        /*
         * Fallback if no tier map is provided:
         * CPU-attached nodes are treated as tier0.
         * Memory-only nodes are treated as tier1.
         *
         * This is not perfect, but it is topology-general.
         */
        if (mdp_node_has_cpu(nid))
                return 0;

        return 1;
}

static bool mdp_node_has_cpu(int nid)
{
#ifdef CONFIG_NUMA
        const struct cpumask *mask;

        if (nid < 0 || nid >= nr_node_ids)
                return false;

        mask = cpumask_of_node(nid);
        return mask && !cpumask_empty(mask);
#else
        return false;
#endif
}

static u32 mdp_node_free_ratio_q8(int nid)
{
        struct pglist_data *pgdat;
        struct zone *zone;
        unsigned long present;
        unsigned long free_pages = 0;

        if (nid < 0 || nid >= nr_node_ids || !node_online(nid))
                return 0;

        pgdat = NODE_DATA(nid);
        if (!pgdat)
                return 0;

        present = pgdat->node_present_pages;

        for (zone = pgdat->node_zones;
             zone < pgdat->node_zones + MAX_NR_ZONES;
             zone++) {
                if (!populated_zone(zone))
                        continue;

                free_pages += zone_page_state(zone, NR_FREE_PAGES);
        }

        if (!present)
                return 0;

        if (free_pages > present)
                free_pages = present;

        return (free_pages << 8) / present;
}

static u32 mdp_node_used_ratio_q8(int nid)
{
        u32 free_q8 = mdp_node_free_ratio_q8(nid);

        if (free_q8 > MDP_Q8)
                free_q8 = MDP_Q8;

        return MDP_Q8 - free_q8;
}

/* -------------------------------------------------------------------------- */
/* AutoNUMA scan-to-fault timestamp table                                      */
/* -------------------------------------------------------------------------- */

#define MDP_SCAN_TABLE_BITS 16
#define MDP_SCAN_TABLE_SIZE (1UL << MDP_SCAN_TABLE_BITS)

struct mdp_scan_slot {
        unsigned long pfn_tag;
        u64 ts_ns;
        unsigned long addr;
        int page_nid;
        int pid;
};

static struct mdp_scan_slot mdp_scan_table[MDP_SCAN_TABLE_SIZE];

void mdp_numa_log_scan(unsigned long addr, unsigned long pfn, int page_nid)
{
        if (READ_ONCE(mdp_numa_mode) == MDP_NUMA_OFF)
                return;

        if (!READ_ONCE(mdp_numa_trace_debug))
                return;

        trace_printk("MDP_SCAN pid=%d comm=%s cpu=%d cpu_nid=%d addr=0x%lx pfn=%lu page_nid=%d ts_ns=%llu\n",
                     current->pid, current->comm,
                     raw_smp_processor_id(),
                     cpu_to_node(raw_smp_processor_id()),
                     addr, pfn, page_nid, ktime_get_ns());
}

void mdp_numa_note_scan_pfn(unsigned long pfn, unsigned long addr, int page_nid)
{
        struct mdp_scan_slot *slot;
        unsigned long idx;
        u64 now;

        if (READ_ONCE(mdp_numa_mode) == MDP_NUMA_OFF)
                return;

        idx = hash_long(pfn, MDP_SCAN_TABLE_BITS);
        slot = &mdp_scan_table[idx];

        now = ktime_get_ns();

        /*
         * Store data first, then publish pfn_tag last.
         * The fault side uses pfn_tag to check whether this slot matches.
         */
        WRITE_ONCE(slot->ts_ns, now);
        WRITE_ONCE(slot->addr, addr);
        WRITE_ONCE(slot->page_nid, page_nid);
        WRITE_ONCE(slot->pid, current->pid);

        smp_store_release(&slot->pfn_tag, pfn + 1);

        mdp_numa_log_scan(addr, pfn, page_nid);
}

u64 mdp_numa_scan_to_fault_pfn_ns(unsigned long pfn)
{
        struct mdp_scan_slot *slot;
        unsigned long tag;
        unsigned long idx;
        u64 ts;
        u64 now;

        idx = hash_long(pfn, MDP_SCAN_TABLE_BITS);
        slot = &mdp_scan_table[idx];

        tag = smp_load_acquire(&slot->pfn_tag);
        if (tag != pfn + 1)
                return 0;

        ts = READ_ONCE(slot->ts_ns);
        if (!ts)
                return 0;

        now = ktime_get_ns();
        if (now <= ts)
                return 0;

        return now - ts;
}

u64 mdp_numa_scan_to_fault_ns(struct folio *folio)
{
        if (!folio)
                return 0;

        return mdp_numa_scan_to_fault_pfn_ns(folio_pfn(folio));
}

/* -------------------------------------------------------------------------- */
/* State construction                                                          */
/* -------------------------------------------------------------------------- */

void mdp_numa_build_state(struct mdp_numa_state *st,
                          struct folio *folio,
                          int cpu_nid,
                          int linux_target_nid,
                          u64 scan_to_fault_time_ns)
{
        int i;
        int j;
        int src_nid = folio ? folio_nid(folio) : NUMA_NO_NODE;

        memset(st, 0, sizeof(*st));

        st->nr_nodes = min_t(int, nr_node_ids, MDP_MAX_NODES);
        st->src_nid = src_nid;
        st->cpu_nid = cpu_nid;
        st->linux_target_nid = linux_target_nid;
        st->scan_to_fault_time_ns = scan_to_fault_time_ns;

        for (i = 0; i < st->nr_nodes; i++) {
                st->node_free_ratio_q8[i] = mdp_node_free_ratio_q8(i);
                st->node_used_ratio_q8[i] = mdp_node_used_ratio_q8(i);
                st->has_cpu[i] = mdp_node_has_cpu(i) ? 1 : 0;
                st->is_memory_only[i] = st->has_cpu[i] ? 0 : 1;
                st->tier_rank[i] = mdp_tier_rank(i);

                for (j = 0; j < st->nr_nodes; j++)
                        st->distance[i][j] = node_distance(i, j);
        }
}

/* -------------------------------------------------------------------------- */
/* Q8 feature helpers                                                          */
/* -------------------------------------------------------------------------- */

static int mdp_bool_q8(bool v)
{
        return v ? MDP_Q8 : 0;
}

/*
 * Return the contribution in normal score units.
 *
 * All features should be Q8:
 *   0   = inactive / minimum
 *   256 = fully active / maximum
 *
 * Therefore, when feature_q8 == 256, term == weight.
 */
static s64 mdp_term_q8(s32 weight, int feature_q8)
{
        return div_s64((s64)weight * feature_q8, MDP_Q8);
}

static void mdp_numa_snapshot_weights(s32 weights[MDP_NUMA_NR_WEIGHTS])
{
        int i;

        for (i = 0; i < MDP_NUMA_NR_WEIGHTS; i++)
                weights[i] = READ_ONCE(mdp_numa_weights[i]);
}


/*
 * scan_to_fault_time_ns can range from usec to seconds.
 * Use a log2 scale so that long delays do not all collapse too early.
 */
static int mdp_feature_scan_q8(u64 scan_to_fault_time_ns)
{
        u64 us;
        int q8;

        if (!scan_to_fault_time_ns)
                return 0;

        us = div_u64(scan_to_fault_time_ns, 1000);
        if (us == 0)
                us = 1;

        q8 = ilog2(us + 1) * 16;

        if (q8 > MDP_Q8)
                q8 = MDP_Q8;

        return q8;
}

static int mdp_distance_q8(const struct mdp_numa_state *st, int dst)
{
        int j;
        int d;
        int min_d = INT_MAX;
        int max_d = 0;

        if (st->cpu_nid < 0 || st->cpu_nid >= st->nr_nodes)
                return 0;

        if (dst < 0 || dst >= st->nr_nodes)
                return 0;

        for (j = 0; j < st->nr_nodes; j++) {
                int v;

                if (!node_online(j))
                        continue;

                v = st->distance[st->cpu_nid][j];

                if (v <= 0)
                        continue;

                if (v < min_d)
                        min_d = v;

                if (v > max_d)
                        max_d = v;
        }

        d = st->distance[st->cpu_nid][dst];

        if (min_d == INT_MAX || max_d <= min_d)
                return 0;

        if (d < min_d)
                d = min_d;

        if (d > max_d)
                d = max_d;

        return ((d - min_d) * 256) / (max_d - min_d);
}

/*
 * Normalize tier rank to Q8.
 *
 * DRAM rank 0 -> 0
 * CXL  rank 1 -> 128
 * PMEM rank 2 -> 256
 */
static int mdp_tier_rank_q8(int tier_rank)
{
        if (tier_rank <= 0)
                return 0;

        if (tier_rank == 1)
                return 128;

        return MDP_Q8;
}

/* -------------------------------------------------------------------------- */
/* Destination safety                                                          */
/* -------------------------------------------------------------------------- */

static bool mdp_dst_is_safe_for_scoring(const struct mdp_numa_state *st, int dst)
{
        if (dst < 0 || dst >= st->nr_nodes)
                return false;

        if (!node_online(dst))
                return false;

        if (dst == st->src_nid)
                return false;

        /*
         * Capacity mask.
         * mdp_numa_min_free_q8 = 13 means about 5% free.
         */
        if (st->node_free_ratio_q8[dst] < READ_ONCE(mdp_numa_min_free_q8))
                return false;

        /*
         * Compatibility rule:
         * do_numa_page() handles hot faulting folios.
         * Do not demote the current faulting folio here.
         *
         * Demotion level 1 will be handled later in vmscan.c:
         * Linux chooses cold victims, MDP chooses destination.
         */
        if (st->tier_rank[dst] > st->tier_rank[st->src_nid])
                return false;

        return true;
}

bool mdp_numa_action_safe(const struct mdp_numa_state *st,
                          const struct mdp_numa_decision *dec)
{
        int dst = dec->dst_nid;

        if (!dec->valid)
                return false;

        if (dec->action == MDP_ACT_IDLE)
                return true;

        if (dst < 0 || dst >= st->nr_nodes)
                return false;

        if (!node_online(dst))
                return false;

        if (dst == st->src_nid)
                return false;

        if (st->node_free_ratio_q8[dst] < READ_ONCE(mdp_numa_min_free_q8))
                return false;

        /*
         * Keep the same no-demotion safety rule as scoring.
         */
        if (st->tier_rank[dst] > st->tier_rank[st->src_nid])
                return false;

        return true;
}

/* -------------------------------------------------------------------------- */
/* Scoring                                                                     */
/* -------------------------------------------------------------------------- */

struct mdp_numa_score_terms {
        int linux_target_q8;
        int cpu_local_q8;
        int dst_free_q8;
        int dst_used_q8;
        int src_used_q8;
        int distance_q8;
        int tier_rank_q8;
        int memory_only_q8;
        int promote_q8;
        int scan_q8;
        int same_cpu_domain_q8;
        int dst_tier0_q8;
        int dst_tier1_q8;
        int dst_tier2plus_q8;
        int reserved_hotcold_q8;

        s64 bias_term;
        s64 linux_target_term;
        s64 cpu_local_term;
        s64 dst_free_term;
        s64 dst_used_term;
        s64 src_used_term;
        s64 distance_term;
        s64 tier_rank_term;
        s64 memory_only_term;
        s64 promote_term;
        s64 scan_term;
        s64 same_cpu_domain_term;
        s64 dst_tier0_term;
        s64 dst_tier1_term;
        s64 dst_tier2plus_term;
        s64 reserved_hotcold_term;

        s64 total_score;
};

static void mdp_numa_score_terms_for_dst(const struct mdp_numa_state *st,
                                         int dst,
                                         int scan_q8,
                                         const s32 weights[MDP_NUMA_NR_WEIGHTS],
                                         struct mdp_numa_score_terms *terms)
{
        bool promote;
        bool same_cpu_domain;
        bool dst_tier0;
        bool dst_tier1;
        bool dst_tier2plus;

        memset(terms, 0, sizeof(*terms));

        terms->scan_q8 = scan_q8;

        if (dst < 0 || dst >= st->nr_nodes)
                return;

        if (st->src_nid < 0 || st->src_nid >= st->nr_nodes)
                return;

        promote = st->tier_rank[st->src_nid] > st->tier_rank[dst];
        same_cpu_domain = st->has_cpu[dst] && dst == st->cpu_nid;

        dst_tier0 = st->tier_rank[dst] == 0;
        dst_tier1 = st->tier_rank[dst] == 1;
        dst_tier2plus = st->tier_rank[dst] >= 2;

        terms->linux_target_q8 = mdp_bool_q8(dst == st->linux_target_nid);
        terms->cpu_local_q8 = mdp_bool_q8(dst == st->cpu_nid);
        terms->dst_free_q8 = st->node_free_ratio_q8[dst];
        terms->dst_used_q8 = st->node_used_ratio_q8[dst];
        terms->src_used_q8 = st->node_used_ratio_q8[st->src_nid];
        terms->distance_q8 = mdp_distance_q8(st, dst);
        terms->tier_rank_q8 = mdp_tier_rank_q8(st->tier_rank[dst]);
        terms->memory_only_q8 = mdp_bool_q8(st->is_memory_only[dst]);
        terms->promote_q8 = mdp_bool_q8(promote);
        terms->same_cpu_domain_q8 = mdp_bool_q8(same_cpu_domain);
        terms->dst_tier0_q8 = mdp_bool_q8(dst_tier0);
        terms->dst_tier1_q8 = mdp_bool_q8(dst_tier1);
        terms->dst_tier2plus_q8 = mdp_bool_q8(dst_tier2plus);
        terms->reserved_hotcold_q8 = 0;

        terms->bias_term =
                weights[0];

        terms->linux_target_term =
                mdp_term_q8(weights[1], terms->linux_target_q8);

        terms->cpu_local_term =
                mdp_term_q8(weights[2], terms->cpu_local_q8);

        terms->dst_free_term =
                mdp_term_q8(weights[3], terms->dst_free_q8);

        terms->dst_used_term =
                mdp_term_q8(weights[4], terms->dst_used_q8);

        terms->src_used_term =
                mdp_term_q8(weights[5], terms->src_used_q8);

        terms->distance_term =
                mdp_term_q8(weights[6], terms->distance_q8);

        terms->tier_rank_term =
                mdp_term_q8(weights[7], terms->tier_rank_q8);

        terms->memory_only_term =
                mdp_term_q8(weights[8], terms->memory_only_q8);

        terms->promote_term =
                mdp_term_q8(weights[9], terms->promote_q8);

        terms->scan_term =
                mdp_term_q8(weights[10], terms->scan_q8);

        terms->same_cpu_domain_term =
                mdp_term_q8(weights[11], terms->same_cpu_domain_q8);

        terms->dst_tier0_term =
                mdp_term_q8(weights[12], terms->dst_tier0_q8);

        terms->dst_tier1_term =
                mdp_term_q8(weights[13], terms->dst_tier1_q8);

        terms->dst_tier2plus_term =
                mdp_term_q8(weights[14], terms->dst_tier2plus_q8);

        terms->reserved_hotcold_term =
                mdp_term_q8(weights[15], terms->reserved_hotcold_q8);

        terms->total_score =
                terms->bias_term +
                terms->linux_target_term +
                terms->cpu_local_term +
                terms->dst_free_term +
                terms->dst_used_term +
                terms->src_used_term +
                terms->distance_term +
                terms->tier_rank_term +
                terms->memory_only_term +
                terms->promote_term +
                terms->scan_term +
                terms->same_cpu_domain_term +
                terms->dst_tier0_term +
                terms->dst_tier1_term +
                terms->dst_tier2plus_term +
                terms->reserved_hotcold_term;
}

static int mdp_numa_logged_infer_weights_once;

static void mdp_numa_log_infer_weights_once(const char *where,
                                            const s32 weights[MDP_NUMA_NR_WEIGHTS])
{
        int i;

        if (!READ_ONCE(mdp_numa_trace_debug))
                return;

        if (READ_ONCE(mdp_numa_logged_infer_weights_once))
                return;

        WRITE_ONCE(mdp_numa_logged_infer_weights_once, 1);

        pr_info("MDP_NUMA_INFER_WEIGHTS: where=%s mode=%d nr_weights=%d\n",
                where,
                READ_ONCE(mdp_numa_mode),
                MDP_NUMA_NR_WEIGHTS);

        for (i = 0; i < MDP_NUMA_NR_WEIGHTS; i++)
                pr_info("MDP_NUMA_INFER_WEIGHTS: w[%d]=%d\n",
                        i, weights[i]);

        pr_info("MDP_NUMA_INFER_WEIGHTS: idle_threshold=%d min_free_q8=%u allow_force=%d\n",
                READ_ONCE(mdp_numa_idle_threshold),
                READ_ONCE(mdp_numa_min_free_q8),
                READ_ONCE(mdp_numa_allow_force_when_linux_idle));
}

struct mdp_numa_decision mdp_numa_decide(const struct mdp_numa_state *st)
{
        struct mdp_numa_decision dec;
        struct mdp_numa_score_terms terms;
        s32 weights[MDP_NUMA_NR_WEIGHTS];
        int dst;
        int best_dst;
        s64 best_score;
        int scan_q8;

        memset(&dec, 0, sizeof(dec));

        dec.src_nid = st->src_nid;
        dec.dst_nid = NUMA_NO_NODE;
        dec.action = MDP_ACT_IDLE;
        dec.valid = 1;
        dec.confidence_q8 = 0;

        best_dst = NUMA_NO_NODE;
        best_score = S64_MIN;

        mdp_numa_snapshot_weights(weights);
        mdp_numa_log_infer_weights_once("mdp_numa_decide", weights);

        if (st->src_nid < 0 || st->src_nid >= st->nr_nodes)
                return dec;

        if (st->linux_target_nid == NUMA_NO_NODE &&
            !READ_ONCE(mdp_numa_allow_force_when_linux_idle))
                return dec;

        scan_q8 = mdp_feature_scan_q8(st->scan_to_fault_time_ns);

        for (dst = 0; dst < st->nr_nodes; dst++) {
                if (!mdp_dst_is_safe_for_scoring(st, dst))
                        continue;

                mdp_numa_score_terms_for_dst(st, dst, scan_q8, weights, &terms);

                if (terms.total_score > best_score) {
                        best_score = terms.total_score;
                        best_dst = dst;
                }
        }

        if (best_dst == NUMA_NO_NODE)
                return dec;

        if (best_score < READ_ONCE(mdp_numa_idle_threshold))
                return dec;

        dec.dst_nid = best_dst;
        dec.action = MDP_ACT_TO_NODE0 + best_dst;

        if (best_score > MDP_Q8 - 1)
                dec.confidence_q8 = MDP_Q8 - 1;
        else if (best_score < 0)
                dec.confidence_q8 = 0;
        else
                dec.confidence_q8 = best_score;

        return dec;
}

/* -------------------------------------------------------------------------- */
/* Debug logging                                                               */
/* -------------------------------------------------------------------------- */

void mdp_numa_log_decision(const char *where,
                           const struct mdp_numa_state *st,
                           const struct mdp_numa_decision *dec)
{
        struct mdp_numa_score_terms terms;
        s32 weights[MDP_NUMA_NR_WEIGHTS];
        int dst;
        int scan_q8;
        int terms_valid;
        u32 free_dst_q8;

        if (!READ_ONCE(mdp_numa_trace_debug))
                return;

        mdp_numa_snapshot_weights(weights);

        dst = dec->dst_nid;
        scan_q8 = mdp_feature_scan_q8(st->scan_to_fault_time_ns);
        terms_valid = 0;
        free_dst_q8 = 0;

        if (dst >= 0 && dst < st->nr_nodes) {
                mdp_numa_score_terms_for_dst(st, dst, scan_q8, weights, &terms);
                terms_valid = 1;
                free_dst_q8 = st->node_free_ratio_q8[dst];
        } else {
                memset(&terms, 0, sizeof(terms));
                terms.scan_q8 = scan_q8;
                terms.scan_term = mdp_term_q8(weights[10], scan_q8);
        }

        trace_printk("MDP_NUMA where=%s mode=%d pid=%d comm=%s src=%d cpu_nid=%d linux_target=%d action=%d dst=%d safe=%d free_dst_q8=%u scan_to_fault_ns=%llu terms_valid=%d score=%lld scan_q8=%d linux_q8=%d cpu_q8=%d free_q8=%d used_q8=%d src_used_q8=%d dist_q8=%d tier_q8=%d memonly_q8=%d promote_q8=%d same_domain_q8=%d tier0_q8=%d tier1_q8=%d tier2plus_q8=%d bias_term=%lld linux_term=%lld cpu_term=%lld free_term=%lld used_term=%lld src_used_term=%lld dist_term=%lld tier_term=%lld memonly_term=%lld promote_term=%lld scan_term=%lld same_domain_term=%lld tier0_term=%lld tier1_term=%lld tier2plus_term=%lld\n",
                     where,
                     READ_ONCE(mdp_numa_mode),
                     current->pid,
                     current->comm,
                     st->src_nid,
                     st->cpu_nid,
                     st->linux_target_nid,
                     dec->action,
                     dec->dst_nid,
                     mdp_numa_action_safe(st, dec) ? 1 : 0,
                     free_dst_q8,
                     st->scan_to_fault_time_ns,
                     terms_valid,
                     terms.total_score,
                     terms.scan_q8,
                     terms.linux_target_q8,
                     terms.cpu_local_q8,
                     terms.dst_free_q8,
                     terms.dst_used_q8,
                     terms.src_used_q8,
                     terms.distance_q8,
                     terms.tier_rank_q8,
                     terms.memory_only_q8,
                     terms.promote_q8,
                     terms.same_cpu_domain_q8,
                     terms.dst_tier0_q8,
                     terms.dst_tier1_q8,
                     terms.dst_tier2plus_q8,
                     terms.bias_term,
                     terms.linux_target_term,
                     terms.cpu_local_term,
                     terms.dst_free_term,
                     terms.dst_used_term,
                     terms.src_used_term,
                     terms.distance_term,
                     terms.tier_rank_term,
                     terms.memory_only_term,
                     terms.promote_term,
                     terms.scan_term,
                     terms.same_cpu_domain_term,
                     terms.dst_tier0_term,
                     terms.dst_tier1_term,
                     terms.dst_tier2plus_term);
}

#define MDP_NUMA_PROC_BUF_SIZE 512

static int mdp_numa_weights_show(struct seq_file *m, void *v)
{
        int i;

        seq_puts(m, "weights:");
        for (i = 0; i < MDP_NUMA_NR_WEIGHTS; i++)
                seq_printf(m, " %d", READ_ONCE(mdp_numa_weights[i]));

        seq_printf(m, "\nidle_threshold: %d\n", READ_ONCE(mdp_numa_idle_threshold));
        seq_printf(m, "min_free_q8: %u\n", READ_ONCE(mdp_numa_min_free_q8));
        seq_printf(m, "allow_force_when_linux_idle: %d\n",
                   READ_ONCE(mdp_numa_allow_force_when_linux_idle));

        return 0;
}

static int mdp_numa_weights_open(struct inode *inode, struct file *file)
{
        return single_open(file, mdp_numa_weights_show, NULL);
}

static ssize_t mdp_numa_weights_write(struct file *file,
                                      const char __user *ubuf,
                                      size_t count,
                                      loff_t *ppos)
{
        char buf[MDP_NUMA_PROC_BUF_SIZE];
        char *p;
        int vals[MDP_NUMA_NR_WEIGHTS + 3];
        int i;
        int ret;

        if (count >= sizeof(buf))
                return -EINVAL;

        if (copy_from_user(buf, ubuf, count))
                return -EFAULT;

        buf[count] = '\0';
        p = buf;

        for (i = 0; i < MDP_NUMA_NR_WEIGHTS + 3; i++) {
                ret = sscanf(p, "%d", &vals[i]);
                if (ret != 1)
                        return -EINVAL;

                while (*p && *p != ' ' && *p != '\t' && *p != '\n')
                        p++;

                while (*p == ' ' || *p == '\t' || *p == '\n')
                        p++;
        }

        for (i = 0; i < MDP_NUMA_NR_WEIGHTS; i++)
                WRITE_ONCE(mdp_numa_weights[i], vals[i]);

        WRITE_ONCE(mdp_numa_idle_threshold, vals[MDP_NUMA_NR_WEIGHTS]);
        WRITE_ONCE(mdp_numa_min_free_q8,
                   vals[MDP_NUMA_NR_WEIGHTS + 1] < 0 ? 0 :
                   vals[MDP_NUMA_NR_WEIGHTS + 1] > 256 ? 256 :
                   vals[MDP_NUMA_NR_WEIGHTS + 1]);

        WRITE_ONCE(mdp_numa_allow_force_when_linux_idle,
                   vals[MDP_NUMA_NR_WEIGHTS + 2] ? 1 : 0);

        /* Allow the next debug inference run to print the new weights once. */
        WRITE_ONCE(mdp_numa_logged_infer_weights_once, 0);

        pr_info("MDP_NUMA: runtime weights updated\n");

        return count;
}

static const struct proc_ops mdp_numa_weights_proc_ops = {
        .proc_open = mdp_numa_weights_open,
        .proc_read = seq_read,
        .proc_lseek = seq_lseek,
        .proc_release = single_release,
        .proc_write = mdp_numa_weights_write,
};

static int __init mdp_numa_proc_init(void)
{
        proc_create("mdp_numa_weights", 0644, NULL,
                    &mdp_numa_weights_proc_ops);

        pr_info("MDP_NUMA: /proc/mdp_numa_weights ready\n");
        return 0;
}
late_initcall(mdp_numa_proc_init);