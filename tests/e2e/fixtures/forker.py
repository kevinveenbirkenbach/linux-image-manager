import subprocess

child = subprocess.Popen(["sleep", "60"])
print(f"child {child.pid}", flush=True)
input("never answered: ")
