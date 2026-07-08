import numpy as np
from stable_baselines3 import PPO
from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize
from main import MemoryTieringEnv # Assuming your env class is in main.py

def run_action_debugger():
    print("Loading normalized environment and model...")
    
    # 1. Rebuild the environment exactly as the AI saw it during training
    base_env = DummyVecEnv([lambda: MemoryTieringEnv()])
    
    try:
        env = VecNormalize.load("vec_normalize.pkl", base_env)
        # Turn off training updates so the test doesn't mess up the stats
        env.training = False 
        env.norm_reward = False 
    except FileNotFoundError:
        print("Error: Could not find 'vec_normalize.pkl'. Make sure you saved it during training!")
        return

    try:
        model = PPO.load("memory_tiering_rl_model")
    except Exception as e:
        print("Error loading model:", e)
        return

    obs = env.reset()
    
    print("\n" + "="*60)
    print(" AI ACTION LOG (100 STEPS)")
    print("="*60)

    do_nothing_count = 0
    migration_attempt_count = 0
    blocked_count = 0

    for step in range(100):
        # deterministic=True forces the AI to pick its absolute best guess (no random exploration)
        action, _ = model.predict(obs, deterministic=True)
        
        # VecEnv wraps data in an extra array dimension, so we grab index [0]
        page_to_move = action[0][0]
        target_node = action[0][1]
        
        # Grab the current waterlevels from the observation to check capacity
        current_waterlevels = obs["waterlevels"][0] 

        if page_to_move == 25:
            print(f"Step {step:03d} | Action: [25, {target_node}] -> DO NOTHING")
            do_nothing_count += 1
        else:
            migration_attempt_count += 1
            is_full = current_waterlevels[target_node] >= 5
            
            if is_full:
                status = "BLOCKED (Node Full -> Demotion Swap Triggered)"
                blocked_count += 1
            else:
                status = "OK (Direct Move)"
                
            print(f"Step {step:03d} | Action: [{page_to_move:02d}, {target_node}] -> Move Page {page_to_move:02d} to Node {target_node} | Status: {status}")

        # Step the environment forward
        obs, reward, done, info = env.step(action)

    print("\n" + "="*60)
    print(" DEBUG SUMMARY")
    print("="*60)
    print(f"Total 'Do Nothing' Actions : {do_nothing_count}")
    print(f"Total Migration Attempts   : {migration_attempt_count}")
    print(f" -> Migrations into Full Nodes: {blocked_count}")
    print("="*60 + "\n")

if __name__ == "__main__":
    run_action_debugger()
