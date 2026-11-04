import os
import re
from openai import OpenAI, AzureOpenAI
import json

# Configuration (environment variables):
#   OPENAI_API_KEY        - key for OpenAI or any OpenAI-compatible endpoint
#   OPENAI_BASE_URL       - optional, e.g. a vLLM / OpenRouter endpoint (OPENAI_API_BASE also accepted)
#   METAAGENT_MODEL       - model name, default gpt-4o (upstream hardcoded gpt-4o)
#   AZURE_OPENAI_API_KEY, AZURE_OPENAI_API_BASE, API_VERSION - Azure; only used if the key is set
#   METAAGENT_MOCK=1      - offline mode: no API calls, scripted replies that walk the FSM

DEFAULT_MODEL = "gpt-4o"

# Callers (e.g. a cost ledger) can register hooks: PRE_CALL_HOOKS run before every API request with (model,)
# and may raise to block it; USAGE_HOOKS run after with (model, usage) where usage is the OpenAI usage object.
PRE_CALL_HOOKS = []
USAGE_HOOKS = []


def _mock_enabled():
    return os.getenv("METAAGENT_MOCK", "0") not in ("", "0", "false", "False")


class LLM():
    def __init__(self, system_prompt="You are a helpful assistant", use_azure=False):
        self.mock = _mock_enabled()
        # Upstream hardcodes use_azure=True for worker agents; fall back to OpenAI when Azure is not configured.
        self.use_azure = use_azure and bool(os.getenv("AZURE_OPENAI_API_KEY"))
        self.model = os.getenv("METAAGENT_MODEL", DEFAULT_MODEL)
        if self.mock:
            self.client = None
        elif self.use_azure:
            self.client = AzureOpenAI(
                api_key=os.getenv("AZURE_OPENAI_API_KEY"),
                azure_endpoint=os.getenv("AZURE_OPENAI_API_BASE"),
                api_version=os.getenv("API_VERSION")
            )
        else:
            self.client = OpenAI(
                api_key=os.getenv("OPENAI_API_KEY"),
                base_url=os.getenv("OPENAI_BASE_URL") or os.getenv("OPENAI_API_BASE") or None,
                max_retries=int(os.getenv("METAAGENT_MAX_RETRIES", "6"))
            )
        self.messages = [{"role": "system", "content": system_prompt}]
        self.system_prompt = system_prompt
        self.token_cost = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def chat(self, message, temperature=0.2, model=None, response_format=None):
        self.messages.append({"role": "user", "content": message})
        if self.mock:
            rsp = self._mock_reply(message)
            self.messages.append({"role": "assistant", "content": rsp})
            return rsp
        model = model or self.model
        for hook in PRE_CALL_HOOKS:
            hook(model)
        extra = {"response_format": response_format} if response_format else {}
        response = self.client.chat.completions.create(
            model=model,
            messages=self.messages,
            temperature=temperature,
            **extra
        )
        for hook in USAGE_HOOKS:
            hook(model, response.usage)
        rsp = response.choices[0].message.content or ""
        self.messages.append({"role": "assistant", "content": rsp})
        self.token_cost += response.usage.total_tokens
        self.prompt_tokens += response.usage.prompt_tokens
        self.completion_tokens += response.usage.completion_tokens
        return rsp

    def _mock_reply(self, message):
        # Emit every transition target listed in this agent's system prompt; MultiAgentSystem.get_next_state
        # then takes the first transition defined for the current state, so the mock walks the FSM's main path.
        targets = [t for t in re.findall(r"<STATE_TRANS>: (\w+)`", self.system_prompt) if t != "None"]
        trans = " ".join(f"<STATE_TRANS>: {t}" for t in dict.fromkeys(targets))
        if "<|submit|>" in message:
            return "[MOCK] final step.\n<|submit|> mock final answer"
        return f"[MOCK] step done (message #{len(self.messages) - 1}).\n{trans}"

    def add_message(self, message):
        self.messages.append({"role": "user", "content": message})

    def add_tool_message(self, message):
        self.messages.append({"role": "user", "content": "[INFO] This is a tool message:\n" + message})

    def get_whole_message(self):
        return self.messages

    def get_token_cost(self):
        return self.token_cost

    def recount_token(self):
        self.token_cost = 0
