import json
import os

transcript_path = r'C:\Users\ASUS\.gemini\antigravity-ide\brain\612f8650-170c-421d-8a0a-d480747a8d91\.system_generated\logs\transcript_full.jsonl'
templates_dir = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates'

# First, extract templates from zip to ensure clean state
import subprocess
import shutil

zip_path = r'c:\Users\ASUS\Downloads\temp_zip\TNI-final-main\templates'
if os.path.exists(zip_path):
    print("Restoring templates from clean zip extraction...")
    for item in os.listdir(zip_path):
        s = os.path.join(zip_path, item)
        d = os.path.join(templates_dir, item)
        if os.path.isdir(s):
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)

# Now replay edits
with open(transcript_path, 'r', encoding='utf-8') as f:
    for line in f:
        if not line.strip(): continue
        try:
            step = json.loads(line)
        except:
            continue
            
        if step.get('type') == 'PLANNER_RESPONSE' and step.get('tool_calls'):
            for tc in step['tool_calls']:
                name = tc.get('name')
                args = tc.get('arguments', {})
                
                # Stop processing if we hit the destructive python script
                if name == 'default_api:run_command':
                    cmd = args.get('CommandLine', '')
                    if 'import os, re' in cmd and 'statuses' in cmd:
                        print("Hit destructive script. Stopping replay.")
                        exit(0)
                        
                target_file = args.get('TargetFile')
                if not target_file:
                    continue
                    
                # We only care about template files
                if not target_file.endswith('.html'):
                    continue
                    
                target_file = target_file.replace('\\', '/')
                if 'templates' not in target_file:
                    continue
                    
                # Get local path
                parts = target_file.split('templates')
                local_file = os.path.join(templates_dir, parts[1].lstrip('/\\'))
                
                if name == 'default_api:write_to_file':
                    print(f"Writing to {local_file}")
                    with open(local_file, 'w', encoding='utf-8') as out:
                        out.write(args.get('CodeContent', ''))
                        
                elif name == 'default_api:replace_file_content':
                    print(f"Replacing in {local_file}")
                    try:
                        with open(local_file, 'r', encoding='utf-8') as src:
                            content = src.read()
                        target = args.get('TargetContent', '')
                        repl = args.get('ReplacementContent', '')
                        if target in content:
                            content = content.replace(target, repl)
                            with open(local_file, 'w', encoding='utf-8') as out:
                                out.write(content)
                        else:
                            print(f"Target not found in {local_file}")
                    except Exception as e:
                        print(f"Error {local_file}: {e}")
                        
                elif name == 'default_api:multi_replace_file_content':
                    print(f"Multi-replacing in {local_file}")
                    try:
                        with open(local_file, 'r', encoding='utf-8') as src:
                            content = src.read()
                        for chunk in args.get('ReplacementChunks', []):
                            target = chunk.get('TargetContent', '')
                            repl = chunk.get('ReplacementContent', '')
                            if target in content:
                                content = content.replace(target, repl)
                            else:
                                print(f"Chunk target not found in {local_file}")
                        with open(local_file, 'w', encoding='utf-8') as out:
                            out.write(content)
                    except Exception as e:
                        print(f"Error {local_file}: {e}")

print("Replay completed successfully.")
