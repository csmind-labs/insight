"""Fine-tuning a small local model to plan. Nothing here is imported by the service."""
import os

# transformers can download optional GPU code from the hub and run it. Training needs neither.
os.environ.update(USE_HUB_KERNELS="NO", HF_HUB_OFFLINE="1", HF_HUB_DISABLE_PROGRESS_BARS="1")
