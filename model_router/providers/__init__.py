"""Wire formats for Azure OpenAI and Claude on Azure AI Foundry."""
from model_router.providers.azure_claude import AzureClaude
from model_router.providers.azure_openai import AzureOpenAI
from model_router.providers.base import Provider, ProviderRequest, ProviderResponse


def provider_for(model: str) -> Provider:
    """claude-* deployments go to the Anthropic endpoint, everything else to Azure OpenAI."""
    return AzureClaude() if model.lower().startswith("claude") else AzureOpenAI()


__all__ = ["AzureClaude", "AzureOpenAI", "Provider", "ProviderRequest", "ProviderResponse", "provider_for"]
