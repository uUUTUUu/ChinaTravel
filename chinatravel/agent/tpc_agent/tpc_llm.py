
import os
import sys
import json
import re
from typing import List, Dict, Any

project_root_path = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
if project_root_path not in sys.path:
    sys.path.append(project_root_path)
if os.path.dirname(project_root_path) not in sys.path:
    sys.path.append(os.path.dirname(project_root_path))

from agent.llms import AbstractLLM, Deepseek, GPT4o, GLM4Plus, Qwen, Mistral, Llama
try:
    from json_repair import repair_json
except ImportError:
    print("Warning: json_repair not installed, using fallback")
    def repair_json(text):
        # Basic fallback to find a json object
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            return match.group()
        return text


# Local Qwen wrapper to load models from tpc_agent directory
class QwenLocal(Qwen):
    """Qwen model that loads from tpc_agent directory instead of chinatravel/local_llm"""
    def __init__(self, model_name, max_model_len=None):
        # Call AbstractLLM.__init__ to initialize base attributes
        AbstractLLM.__init__(self)
        
        # Use relative path from project_root as required by organizers
        # project_root_path points to chinatravel/ directory (3 levels up from this file)
        self.path = os.path.join(project_root_path, "agent", "tpc_agent", model_name)
        
        # Rest of initialization is same as parent Qwen class
        from vllm import LLM, SamplingParams
        from transformers import AutoTokenizer, AutoConfig
        
        os.environ["VLLM_ALLOW_LONG_MAX_MODEL_LEN"] = "1" 
        if "Qwen3" in model_name:    
            self.sampling_params = SamplingParams(temperature=0.6, top_p=0.95, top_k=20, max_tokens=4096)
        else:
            self.sampling_params = SamplingParams(temperature=0, top_p=0.001, max_tokens=4096)

        if max_model_len is not None and max_model_len > 32768:
            config = AutoConfig.from_pretrained(self.path)
            config.rope_scaling = {
                    "type": "yarn", 
                    "factor": max_model_len//32768,
                    "original_max_position_embeddings": 32768
                }
            config.save_pretrained(self.path)
            os.environ["VLLM_ALLOW_LONG_MAX_MODEL_LEN"] = "1"
        else:
            config = AutoConfig.from_pretrained(self.path)
            if "rope_scaling" in config.to_dict():
                del config.rope_scaling
            config.save_pretrained(self.path)

        self.tokenizer = AutoTokenizer.from_pretrained(self.path)

        if max_model_len is None:
            max_model_len = 32768
            
        self.llm = LLM(
            model=self.path,
            gpu_memory_utilization=0.95,
            max_model_len=max_model_len,
            enable_prefix_caching=(max_model_len>=32768),
        )

        self.name = model_name
        self.max_model_len = max_model_len


class TPCLLM(AbstractLLM):
    def __init__(self, model_name="Qwen3-14B", **kwargs):
        super().__init__()
        self.model_name = model_name
        self.backend_llm = self._init_backend_llm(model_name, **kwargs)
        self.name = f"TPCLLM-{model_name}"
        # For compatibility with BaseAgent
        self.backbone_llm = self.backend_llm
        print(f"TPCLLM initialized with model: {model_name}")

    def _init_backend_llm(self, model_name, **kwargs):
        """Initializes the backend LLM."""
        try:
            if model_name == "deepseek":
                return Deepseek()
            elif model_name == "gpt-4o":
                return GPT4o()
            elif model_name == "glm4-plus":
                return GLM4Plus()
            elif "Qwen" in model_name:
                max_model_len = kwargs.get('max_model_len', 32768)
                print(f"Initializing Qwen model: {model_name}")
                return QwenLocal(model_name, max_model_len=max_model_len)
            elif model_name == "mistral":
                max_model_len = kwargs.get('max_model_len', 32768)
                return Mistral(max_model_len=max_model_len)
            elif "Llama" in model_name:
                return Llama(model_name)
            else:
                print(f"Warning: Unknown model {model_name}, using Qwen3-14B as default.")
                return QwenLocal("Qwen3-14B", max_model_len=32768)
        except Exception as e:
            print(f"Failed to initialize {model_name}: {e}. Falling back to EmptyLLM.")
            return EmptyLLMFallback()

    def _get_response(self, messages, one_line, json_mode):
        """Gets the response from the backend LLM."""
        try:
            response = self.backend_llm(messages, one_line=one_line, json_mode=json_mode)
            
            if hasattr(self.backend_llm, 'input_token_count'):
                self.input_token_count += getattr(self.backend_llm, 'input_token_count', 0)
                self.input_token_maxx = max(self.input_token_maxx, getattr(self.backend_llm, 'input_token_maxx', 0))
            if hasattr(self.backend_llm, 'output_token_count'):
                self.output_token_count += getattr(self.backend_llm, 'output_token_count', 0)
            
            if json_mode and response:
                try:
                    json.loads(response)
                except json.JSONDecodeError:
                    response = repair_json(response)
            
            return response
        except Exception as e:
            print(f"Error getting response from TPCLLM: {e}")
            return '{"error": "LLM request failed."}'

    def generate_messages(self, messages, *, json_mode=False):
        """Preserve system/user roles for the validated extraction prompt."""
        return self._get_response(messages, one_line=False, json_mode=json_mode)

    def generate(self, prompt: str, max_tokens: int = 2048, **kwargs) -> str:
        """Generates a text response for a given prompt."""
        try:
            messages = [{"role": "user", "content": prompt}]
            json_mode = kwargs.get("json_mode", False)
            one_line = kwargs.get("one_line", False)
            return self._get_response(messages, one_line=one_line, json_mode=json_mode)
        except Exception as e:
            print(f"Error in generate method: {e}")
            return f'{{"error": "{str(e)}"}}'


class EmptyLLMFallback(AbstractLLM):
    """A fallback LLM that does nothing."""
    def __init__(self):
        super().__init__()
        self.name = "EmptyLLM"
        self.backbone_llm = self

    def _get_response(self, messages, one_line, json_mode):
        print("Warning: Using EmptyLLMFallback. No LLM is configured.")
        return '{"error": "No LLM configured."}'
