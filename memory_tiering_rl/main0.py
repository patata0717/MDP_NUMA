import gymnasium as gym
from gymnasium import spaces
import numpy as np
from sb3_contrib import MaskablePPO
from sb3_contrib.common.wrappers import ActionMasker

class PageAccessTrace:
    def __init__(self, num_pages=25, alpha=0.2):
        self.num_pages = num_pages
        self.alpha = alpha
        
        self.cpu0_trace = np.loadtxt("cpu0_ex.txt", dtype=int)
        self.cpu1_trace = np.loadtxt("cpu1_ex.txt", dtype=int)
        self.seq_len = len(self.cpu0_trace)
        
        self.ewma_cpu0 = np.zeros(self.num_pages, dtype=np.float32)
        self.ewma_cpu1 = np.zeros(self.num_pages, dtype=np.float32)
        self.step_idx = 0

    def get_next_ewma(self):
        self.ewma_cpu0 *= (1 - self.alpha)
        self.ewma_cpu1 *= (1 - self.alpha)
        
        p0 = self.cpu0_trace[self.step_idx % self.seq_len]
        p1 = self.cpu1_trace[self.step_idx % self.seq_len]
        
        if p0 != -1:
            self.ewma_cpu0[p0] += self.alpha
        if p1 != -1:
            self.ewma_cpu1[p1] += self.alpha
            
        self.step_idx += 1
        return self.ewma_cpu0.copy(), self.ewma_cpu1.copy()

class MemoryTieringEnv(gym.Env):
    def __init__(self):
        super().__init__()
        self.num_pages = 25
        self.capacities = np.array([5, 5, 5, 5, 5, 5])
        
        self.slit = np.array([
            [10, 21, 17, 25, 28, 28], 
            [21, 10, 28, 36, 17, 17], 
            [17, 28, 10, 21, 36, 36], 
            [25, 36, 21, 10, 45, 45], 
            [28, 17, 36, 45, 10, 21], 
            [28, 17, 36, 45, 21, 10]  
        ], dtype=np.float32)

        self.action_space = spaces.Discrete((self.num_pages * 6) + 1)
        
        self.observation_space = spaces.Dict({
            "locations": spaces.MultiDiscrete([6] * self.num_pages),
            "ewma_cpu0": spaces.Box(0, 1, (self.num_pages,)),
            "ewma_cpu1": spaces.Box(0, 1, (self.num_pages,)),
            "waterlevels": spaces.Box(0, 5, (6,)) 
        })
        
        self.trace = PageAccessTrace(num_pages=self.num_pages)
        self.current_locations = np.zeros(self.num_pages, dtype=int)
        self.current_step = 0

    def valid_action_mask(self):
        mask = np.zeros(self.action_space.n, dtype=bool)
        
        # ALLOW DO NOTHING: The AI can rest when the system is optimized.
        mask[150] = True 
        
        wls = np.bincount(self.current_locations, minlength=6)
        
        for p in range(self.num_pages):
            for n in range(6):
                # BAN INVALID MOVES: 
                # The move is only legal if the target is NOT the current node, 
                # AND the target node physically has free space (< 5).
                if self.current_locations[p] != n and wls[n] < self.capacities[n]:
                    mask[p * 6 + n] = True
                    
        return mask

    def reset(self, seed=None, options=None):
        super().reset(seed=seed)
        self.trace = PageAccessTrace(num_pages=self.num_pages)
        
        random_start = np.random.randint(0, max(1, self.trace.seq_len - 20))
        self.trace.step_idx = random_start

        e0, e1 = self.trace.get_next_ewma()
        
        available_slots = np.repeat(np.arange(6), 5) 
        np.random.shuffle(available_slots)
        self.current_locations = available_slots[:self.num_pages].copy()
        
        wls = np.bincount(self.current_locations, minlength=6).astype(np.float32)
        
        self.current_step = 0
        
        obs = {
            "locations": self.current_locations.copy(), 
            "ewma_cpu0": e0, 
            "ewma_cpu1": e1, 
            "waterlevels": wls
        }
        return obs, {}

    def step(self, action):
        curr_idx = self.trace.step_idx
        p0_accessed = self.trace.cpu0_trace[curr_idx % self.trace.seq_len]
        p1_accessed = self.trace.cpu1_trace[curr_idx % self.trace.seq_len]

        lat_cpu0 = self.slit[0, self.current_locations[p0_accessed]] if p0_accessed != -1 else 0
        lat_cpu1 = self.slit[1, self.current_locations[p1_accessed]] if p1_accessed != -1 else 0
        
        reward = -(lat_cpu0 + lat_cpu1)

        # Apply Migration / Hardware Swap
        if action != 150:
            reward -= 1.0
            page_to_migrate = action // 6
            target_node = action % 6
            # The mask guarantees this target_node has space!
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
        
        # Returned a clean, empty info dictionary instead of calculating the oracle
        return obs, float(reward), False, truncated, {}

def mask_fn(env: gym.Env) -> np.ndarray:
    return env.valid_action_mask()

if __name__ == "__main__":
    base_env = MemoryTieringEnv()
    env = ActionMasker(base_env, mask_fn)
    
    # --- UPGRADED AI PSYCHOLOGY ---
    model = MaskablePPO(
        "MultiInputPolicy", 
        env, 
        verbose=1, 
        tensorboard_log="./logs/",
        ent_coef=0.1,          # (1) Increased Exploration so it tries swaps early
        gamma=0.9997,           # (2) Long-Term Vision: Look 1,000 steps ahead!
        learning_rate=0.0003,  # (3) Slower learning so it doesn't give up immediately
        batch_size=256
    )
    
    print("Training started with Swapping & Long-Term Vision...")
    
    # Removed the callback completely
    model.learn(total_timesteps=100000)
    model.save("memory_tiering_rl_model")
    print("Saved memory_tiering_rl_model.zip!")

    # --- TEST RUN ---
    print("\n" + "="*50)
    print("FINAL TEST RUN: AI ACTION LOG")
    print("="*50)

    np.random.seed(42)     # Lock the random shuffle!
    obs, _ = env.reset()
    env.unwrapped.trace.step_idx = 0 

    for step in range(100):
        action_masks = mask_fn(env.unwrapped)
        action, _ = model.predict(obs, action_masks=action_masks, deterministic=True)
        
        if action == 150:
            print(f"Step {step:03d} | Action: DO NOTHING")
        else:
            page_to_move = action // 6
            target_node = action % 6
            wls = np.bincount(env.unwrapped.current_locations, minlength=6)
            
            # Print whether it did a clean move or a demotion swap
            if wls[target_node] >= 5:
                print(f"Step {step:03d} | Action: Move P{page_to_move:02d} to Node {target_node} | Status: DEMOTION SWAP")
            else:
                print(f"Step {step:03d} | Action: Move P{page_to_move:02d} to Node {target_node} | Status: DIRECT MOVE")

        obs, reward, done, truncated, info = env.step(action)
    print("="*50 + "\n")