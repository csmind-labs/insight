"""Settings, read from the environment once per call so tests can change them."""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def on_lambda():
    return bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME"))


def var_dir():
    path = Path(os.getenv("INSIGHT_VAR", "/tmp/insight" if on_lambda() else HERE / "var"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def model_dir():
    return Path(os.getenv("INSIGHT_MODELS", HERE / "models"))


def planner_dir():
    """The fine-tuned planner. Kept apart from the search models, which are packaged for Lambda."""
    return Path(os.getenv("INSIGHT_PLANNER_MODEL", var_dir() / "planner" if on_lambda() else HERE / "var" / "planner"))


def bucket():
    """S3 bucket for landing files and snapshots. Empty means local disk."""
    return os.getenv("INSIGHT_BUCKET", "")


def planner_mode():
    """``auto`` uses the hosted model when one is configured, otherwise the rules.

    ``local`` plans with the fine-tuned model on this machine. A hosted model
    still writes the answer when one is configured.
    """
    return os.getenv("INSIGHT_PLANNER", "auto")


def local_planner():
    return planner_mode() == "local"


def llm_configured():
    if planner_mode() == "rules":
        return False
    if planner_mode() == "llm":
        return True
    if os.getenv("LLM_BACKEND") == "bedrock":
        return bool(os.getenv("BEDROCK_MODEL_ARN"))
    return bool(os.getenv("GROQ_API_KEY") or os.getenv("GROQ_KEY_PARAMETER"))
