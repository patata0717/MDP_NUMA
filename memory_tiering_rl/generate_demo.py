import os
import sys
import json
import numpy as np
import matplotlib.pyplot as plt
import gymnasium as gym
from sb3_contrib import MaskablePPO
from sb3_contrib.common.wrappers import ActionMasker
from main import MemoryTieringEnv

def mask_fn(env: gym.Env) -> np.ndarray:
    return env.valid_action_mask()

def generate_interactive_demo(model_name):
    frame_dir = f"demo_frames_{model_name}"
    html_file = f"viewer_{model_name}.html"
    
    os.makedirs(frame_dir, exist_ok=True)
    
    base_env = MemoryTieringEnv()
    env = ActionMasker(base_env, mask_fn)
    
    try:
        model = MaskablePPO.load(model_name)
    except Exception as e:
        print(f"Error: Could not load '{model_name}.zip'. Did you run main.py first?")
        return
        
    np.random.seed(42)     # <--- ADD THIS: Use the exact same lock!
    obs, _ = env.reset()
    
    # Force the trace to start at 0 so the demo sequence is identical every time
    env.unwrapped.trace.step_idx = 0
    
    # Dynamically grab the exact length of your trace files!
    max_steps = env.unwrapped.trace.seq_len
    print(f"Generating {max_steps} frames for {model_name}...")
    step_data = []

    for step in range(max_steps):
        action_masks = mask_fn(env.unwrapped)
        action, _ = model.predict(obs, action_masks=action_masks, deterministic=True)
        
        if action == 150:
            action_str = "DO NOTHING"
        else:
            action_str = f"Move P{action // 6:02d} to Node {action % 6}"
        
        current_idx = env.unwrapped.trace.step_idx
        curr_p0 = env.unwrapped.trace.cpu0_trace[current_idx % max_steps]
        curr_p1 = env.unwrapped.trace.cpu1_trace[current_idx % max_steps]
        
        locations = obs["locations"]
        ewma0 = obs["ewma_cpu0"]
        ewma1 = obs["ewma_cpu1"]
        
        obs, reward, _, _, info = env.step(action)
        
        p0_str = f"P{int(curr_p0):02d}" if curr_p0 != -1 else "Idle"
        p1_str = f"P{int(curr_p1):02d}" if curr_p1 != -1 else "Idle"
        
        # --- Plotting ---
        fig, ax = plt.subplots(figsize=(14, 8)) 
        node_counts = [np.sum(locations == n) for n in range(6)]
        colors = ['#1f77b4', '#1f77b4', '#2ca02c', '#ff7f0e', '#2ca02c', '#2ca02c']
        
        bars = ax.bar(range(6), node_counts, color=colors, alpha=0.7)
        ax.axhline(y=5, color='r', linestyle='--', label='Cap Limit (5)')
        
        node_labels = ['DRAM 0\n(Fast CPU0)', 'DRAM 1\n(Fast CPU1)', 'CXL 2', 'PMEM 3\n(Slowest)', 'CXL 4', 'CXL 5']
        ax.set_xticks(range(6))
        ax.set_xticklabels(node_labels)
        ax.set_ylim(0, 7)
        
        for node_id in range(6):
            pages_in_node = np.where(locations == node_id)[0]
            y_offset = 0.5
            for p_id in pages_in_node:
                is_active = (p_id == curr_p0 or p_id == curr_p1)
                box_color = "red" if is_active else "black"
                weight = "bold" if is_active else "normal"
                
                # --- DUAL EWMA VISUALIZATION ---
                h0 = ewma0[p_id]
                h1 = ewma1[p_id]
                
                label_text = f"P{p_id:02d}\nC0: {h0:.2f} | C1: {h1:.2f}"
                
                # Color code based on which CPU is heating it up
                if h0 > 0.4 and h1 > 0.4:
                    bg_color = '#e6ccff' # Purple (Hot on both)
                elif h0 > 0.4:
                    bg_color = '#ffe6e6' # Pink (Hot on CPU0)
                elif h1 > 0.4:
                    bg_color = '#e6f2ff' # Blue (Hot on CPU1)
                else:
                    bg_color = 'white'   # Cold
                    
                ax.text(node_id, y_offset, label_text, ha='center', va='center', 
                        bbox=dict(facecolor=bg_color, edgecolor=box_color, boxstyle='round,pad=0.3'),
                        fontsize=8, fontweight=weight)
                y_offset += 1.0

        plt.title(f"Model: {model_name} | Step {step:03d} | AI Decision: {action_str}")
        plt.xlabel("Memory Nodes")
        plt.ylabel("Number of Pages")
        
        frame_path = f"{frame_dir}/step_{step}.png"
        plt.savefig(frame_path)
        plt.close()
        
        step_data.append({
            "step": step,
            "p0": p0_str,
            "p1": p1_str,
            "action": action_str,
            "reward": round(reward, 2)
        })

    step_data_json = json.dumps(step_data)

    # The HTML string now dynamically uses max_steps to set the slider bounds
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Tiering Viewer: {model_name}</title>
        <style>
            body {{ font-family: sans-serif; text-align: center; background: #f4f4f4; }}
            .container {{ background: white; margin: 20px auto; padding: 20px; width: 90%; max-width: 1200px; border-radius: 10px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }}
            img {{ max-width: 100%; height: auto; border: 1px solid #ddd; }}
            .controls {{ margin: 20px; }}
            input[type=range] {{ width: 60%; }}
            .stats {{ font-size: 1.2em; color: #333; margin-bottom: 10px; }}
            .action-log {{ font-size: 1.1em; color: #8e44ad; font-weight: bold; margin-bottom: 15px; }}
            span {{ font-weight: bold; color: #e74c3c; }}
            .model-badge {{ display: inline-block; background: #3498db; color: white; padding: 5px 15px; border-radius: 20px; margin-bottom: 15px; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="model-badge">Current Brain: {model_name}</div>
            <div class="stats" id="stat-text">Step: 0 | CPU0: <span>Idle</span> | CPU1: <span>Idle</span></div>
            <div class="action-log" id="action-text">Action: Loading...</div>
            <img id="frame-display" src="{frame_dir}/step_0.png">
            <div class="controls">
                <button onclick="changeStep(-1)">PREV</button>
                <input type="range" id="step-slider" min="0" max="{max_steps - 1}" value="0" oninput="updateStep(this.value)">
                <button onclick="changeStep(1)">NEXT</button>
            </div>
        </div>

        <script>
            const stepData = {step_data_json};
            const imgElement = document.getElementById('frame-display');
            const statText = document.getElementById('stat-text');
            const actionText = document.getElementById('action-text');
            const slider = document.getElementById('step-slider');

            function updateStep(val) {{
                val = parseInt(val);
                imgElement.src = "{frame_dir}/step_" + val + ".png";
                const data = stepData[val];
                
                statText.innerHTML = "Step: " + val + " | CPU0 Access: <span>" + data.p0 + "</span> | CPU1 Access: <span>" + data.p1 + "</span> | Reward: " + data.reward;
                actionText.innerHTML = "AI Command Executed: " + data.action;
                
                slider.value = val;
            }}

            function changeStep(delta) {{
                let newVal = parseInt(slider.value) + delta;
                if (newVal >= 0 && newVal <= {max_steps - 1}) {{
                    updateStep(newVal);
                }}
            }}
            updateStep(0);
        </script>
    </body>
    </html>
    """
    
    with open(html_file, "w") as f:
        f.write(html_content)
    
    print(f"Success! Saved to {html_file} and /{frame_dir}/")

if __name__ == "__main__":
    if len(sys.argv) > 1:
        target_model = sys.argv[1].replace('.zip', '')
        generate_interactive_demo(target_model)
    else:
        generate_interactive_demo("memory_tiering_rl_model")