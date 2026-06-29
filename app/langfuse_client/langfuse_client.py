from pydantic import BaseModel
from langfuse import Langfuse
from pydantic_ai import Agent
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openrouter import OpenRouterProvider

from ..core.config import settings
from ..workflow_engine.schemas.common_contracts import ModelName


# Maps each selectable model name (defined in common_contracts.ModelName, the
# single source of truth) → its OpenRouter model id. Keep the keys in sync with
# the enum; a missing entry raises ModelNotSupportedError below.
supported_models: dict[ModelName, str] = {
    ModelName.DEEPSEEK: "deepseek/deepseek-v4-flash",       # $0.14 / $0.28
    ModelName.QWEN:     "qwen/qwen3.7-plus",                # $0.32 / $1.28
    ModelName.GEMINI:   "google/gemini-3.1-flash-lite",     # $0.25 / $1.50
    ModelName.LLAMA:    "meta-llama/llama-3.1-8b-instruct"  # $0.02 / $0.03
}

class ModelNotSupportedError(Exception):
    """
    raises when the user inputs a model name that is not 
    """

class LangfuseClient:
    def __init__(self):
        # Langfuse client. Constructor (not get_client) initializes the singleton
        # from explicit creds — get_client() only *retrieves* an already-initialized
        # client and would otherwise need the keys exported into os.environ, which
        # pydantic-settings does not do. Kept on self to flush() at shutdown.
        self.langfuse = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )

        # Turn on Pydantic AI -> OTel instrumentation -> Langfuse
        Agent.instrument_all()

    def return_agent(self, name: ModelName, output_type: type[BaseModel], prompt: str): # return agent that can then be run with agent.run(input)
        if name in supported_models:
            model = OpenAIChatModel(
                supported_models[name],
                provider=OpenRouterProvider(
                    api_key=settings.openrouter_api_key
                )
            )
        else:
            raise ModelNotSupportedError("") # TODO: add error message
        
        return Agent(
            model,
            output_type=output_type,
            instructions=prompt
        )


_client: LangfuseClient | None = None


def get_langfuse_client() -> LangfuseClient:
    """LangFuse Client for logging and supervising any requests to LLM."""
    global _client
    if _client is None:
        _client = LangfuseClient()
    return _client
        


