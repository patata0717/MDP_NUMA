import gymnasium as gym
from gymnasium import spaces
import numpy as np
from sb3_contrib import MaskablePPO
from sb3_contrib.common.wrappers import ActionMasker

class PageAccessTrace:
    def __init__(self, num_pages=25, alpha=0.2):
        self.num_pages = num_pages
        self.alpha = alpha
        
        self.cpu0_trace = np.loadtxt("cpu0.txt", dtype=int)
        self.cpu1_trace = np.loadtxt("cpu1.txt", dtype=int)
        self.seq_len = len(self.cpu0_trace)
        
        self.ewma_cpu0 = np.zeros(self.num_pages, dtype=np.float32)
        self.ewma_cpu1 = np.zeros(self.num_pages, dtype=np.float32)
        self.step_idx = 0

    def get_next_ewma(self):
        self.ewma_cpu0 *= (1 - self.alpha)
        self.ewma_cpu1 *= (1 - self.alpha)
        
        p0 = self.cpu0_trace[self.step_idx % self.seq_len]
        p1 = self.cpu1_trace[self.step_idx % self.seq_len]
        
        if p0 != -1 and p0 < self.num_pages:
            self.ewma_cpu0[p0] += self.alpha
        if p1 != -1 and p1 < self.num_pages:
            self.ewma_cpu1[p1] += self.alpha
            
        self.step_idx += 1
        return self.ewma_cpu0.copy(), self.ewma_cpu1.copy()

class MemoryTieringEnv(gym.Env):
    def __init__(self, num_pages=25): # <-- Parameterized here!
        super().__init__()
        self.num_pages = num_pages
        self.capacities = np.array([120, 120, 120, 120, 120, 120])
        
        # Safety Check: Ensure we have enough physical capacity for the pages
        if self.num_pages > np.sum(self.capacities):
            raise ValueError(f"Cannot fit {self.num_pages} pages into {np.sum(self.capacities)} total slots!")
        
        self.slit = np.array([
            [10, 21, 17, 25, 28, 28], 
            [21, 10, 28, 36, 17, 17], 
            [17, 28, 10, 21, 36, 36], 
            [25, 36, 21, 10, 45, 45], 
            [28, 17, 36, 45, 10, 21], 
            [28, 17, 36, 45, 21, 10]  
        ], dtype=np.float32)

        # --- HARDWARE DOMAINS & TIMERS ---
        self.cpu0_nodes = {0, 2, 3}
        self.cpu1_nodes = {1, 4, 5}
        
        self.node_timers = np.zeros(6, dtype=int)
        self.upi_timer = 0                        
        # ---------------------------------

        # --- DYNAMIC ACTION SPACE ---
        self.do_nothing_action = self.num_pages * 6  # Automatically scales
        self.action_space = spaces.Discrete(self.do_nothing_action + 1)
        
        self.observation_space = spaces.Dict({
            "locations": spaces.MultiDiscrete([6] * self.num_pages),
            "ewma_cpu0": spaces.Box(0, 1, (self.num_pages,)),
            "ewma_cpu1": spaces.Box(0, 1, (self.num_pages,)),
            "waterlevels": spaces.Box(0, np.max(self.capacities), (6,)) 
        })
        
        self.trace = PageAccessTrace(num_pages=self.num_pages)
        self.current_locations = np.zeros(self.num_pages, dtype=int)
        self.current_step = 0

    def valid_action_mask(self):
        mask = np.zeros(self.action_space.n, dtype=bool)
        
        # Use the dynamic variable instead of 150
        mask[self.do_nothing_action] = True 
        
        wls = np.bincount(self.current_locations, minlength=6)
        
        for p in range(self.num_pages):
            src_node = self.current_locations[p]
            
            if self.node_timers[src_node] > 0:
                continue
                
            for target_node in range(6):
                if src_node == target_node or wls[target_node] >= self.capacities[target_node]:
                    continue
                    
                if self.node_timers[target_node] > 0:
                    continue
                    
                crosses_upi = (src_node in self.cpu0_nodes and target_node in self.cpu1_nodes) or \
                              (src_node in self.cpu1_nodes and target_node in self.cpu0_nodes)
                              
                if crosses_upi and self.upi_timer > 0:
                    continue
                    
                mask[p * 6 + target_node] = True
                    
        return mask

    def reset(self, seed=None, options=None):
        super().reset(seed=seed)
        self.trace = PageAccessTrace(num_pages=self.num_pages)
        
        random_start = np.random.randint(0, max(1, self.trace.seq_len - 20))
        self.trace.step_idx = random_start

        e0, e1 = self.trace.get_next_ewma()
        
        # Dynamically scale available slots based on actual capacity array
        available_slots = np.repeat(np.arange(6), self.capacities) 
        np.random.shuffle(available_slots)
        self.current_locations = available_slots[:self.num_pages].copy()
        
        wls = np.bincount(self.current_locations, minlength=6).astype(np.float32)
        
        self.current_step = 0
        
        self.node_timers = np.zeros(6, dtype=int)
        self.upi_timer = 0
        
        obs = {
            "locations": self.current_locations.copy(), 
            "ewma_cpu0": e0, 
            "ewma_cpu1": e1, 
            "waterlevels": wls
        }
        return obs, {}

    def step(self, action):
        self.node_timers = np.maximum(0, self.node_timers - 1)
        self.upi_timer = max(0, self.upi_timer - 1)
        
        curr_idx = self.trace.step_idx
        p0_accessed = self.trace.cpu0_trace[curr_idx % self.trace.seq_len]
        p1_accessed = self.trace.cpu1_trace[curr_idx % self.trace.seq_len]

        # Prevent out-of-bounds index errors if the trace contains page IDs > num_pages
        lat_cpu0 = self.slit[0, self.current_locations[p0_accessed]] if (p0_accessed != -1 and p0_accessed < self.num_pages) else 0
        lat_cpu1 = self.slit[1, self.current_locations[p1_accessed]] if (p1_accessed != -1 and p1_accessed < self.num_pages) else 0
        
        reward = -(lat_cpu0 + lat_cpu1)

        # Apply Migration (Check against dynamic variable)
        if action != self.do_nothing_action:
            reward -= 0.0 # Energy Tax
            
            page_to_migrate = action // 6
            target_node = action % 6
            src_node = self.current_locations[page_to_migrate]
            
            distance = self.slit[src_node, target_node]
            if distance < 20:
                duration = 0 
            elif distance < 40:
                duration = 1 
            else:
                duration = 2 
                
            if duration > 0:
                self.node_timers[src_node] = max(self.node_timers[src_node], duration)
                self.node_timers[target_node] = max(self.node_timers[target_node], duration)
                
                crosses_upi = (src_node in self.cpu0_nodes and target_node in self.cpu1_nodes) or \
                              (src_node in self.cpu1_nodes and target_node in self.cpu0_nodes)
                if crosses_upi:
                    self.upi_timer = max(self.upi_timer, duration)

            self.current_locations[page_to_migrate] = target_node

        e0, e1 = self.trace.get_next_ewma()
        wls = np.bincount(self.current_locations, minlength=6)
        
        obs = {
            "locations": self.current_locations.copy(), 
            "ewma_cpu0": e0, 
            "ewma_cpu1": e1, 
            "waterlevels": wls.astype(np.float32)
        }
        
        self.current_step += 1
        truncated = self.current_step >= self.trace.seq_len 
        
        return obs, float(reward), False, truncated, {}

def mask_fn(env: gym.Env) -> np.ndarray:
    return env.valid_action_mask()

if __name__ == "__main__":
    # --- NOW YOU CAN EASILY CHANGE THE NUMBER OF PAGES HERE ---
    TOTAL_PAGES = 607 
    
    base_env = MemoryTieringEnv(num_pages=TOTAL_PAGES)
    env = ActionMasker(base_env, mask_fn)
    
    model = MaskablePPO(
        "MultiInputPolicy", 
        env, 
        verbose=1, 
        tensorboard_log="./logs/",
        ent_coef=0.1,          
        gamma=0.9997,          
        learning_rate=0.0003,  
        batch_size=256
    )
    
    print(f"Training started for {TOTAL_PAGES} pages...")
    
    model.learn(total_timesteps=2000000)
    model.save("memory_tiering_rl_model")

    print("\n" + "="*50)
    print("FINAL TEST RUN: AI ACTION LOG")
    print("="*50)

    np.random.seed(42) 
    obs, _ = env.reset()
    env.unwrapped.trace.step_idx = 0 

    for step in range(env.unwrapped.trace.seq_len):
        action_masks = mask_fn(env.unwrapped)
        action, _ = model.predict(obs, action_masks=action_masks, deterministic=True)
        
        if action == env.unwrapped.do_nothing_action: # Dynamically handles any size
            print(f"Step {step:03d} | Action: DO NOTHING")
        else:
            page_to_move = action // 6
            target_node = action % 6
            wls = np.bincount(env.unwrapped.current_locations, minlength=6)
            
            if wls[target_node] >= env.unwrapped.capacities[target_node]:
                print(f"Step {step:03d} | Action: Move P{page_to_move:02d} to Node {target_node} | Status: DEMOTION SWAP")
            else:
                print(f"Step {step:03d} | Action: Move P{page_to_move:02d} to Node {target_node} | Status: DIRECT MOVE")

        obs, reward, done, truncated, info = env.step(action)
    print("="*50 + "\n")