"""Windows TLS transport adapter for the installed Core OpenAI client.

The SDK certificate loader uses POSIX-only file flags. Keep its model/tool
protocol and lifecycle, but use Python's verified SSL context on Windows.
"""

import os
import ssl

import httpx
from openai import AsyncOpenAI
from openjiuwen.core.common.security.url_utils import UrlUtils
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient


class WindowsOpenAIModelClient(OpenAIModelClient):
    __client_name__ = ["PaperOpenAIWindows"]

    def _create_async_openai_client(self, timeout=None):
        config = self.model_client_config
        if config.verify_ssl is not True:
            raise ValueError("The paper Agent model transport requires TLS verification.")
        context = ssl.create_default_context(cafile=config.ssl_cert)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        transport = httpx.AsyncClient(
            proxy=UrlUtils.get_global_proxy_url(config.api_base), verify=context,
        )
        return AsyncOpenAI(
            api_key=config.api_key, base_url=config.api_base, http_client=transport,
            timeout=config.timeout if timeout is None else timeout, max_retries=config.max_retries,
        )


def model_client_provider(provider):
    if os.name == "nt" and provider.strip().lower() == "openai":
        return "PaperOpenAIWindows"
    return provider


def paper_model_configs(api_key, timeout=45):
    import certifi
    from openjiuwen.core.foundation.llm import ModelClientConfig, ModelRequestConfig

    client = ModelClientConfig(
        client_provider=model_client_provider(os.getenv("MODEL_PROVIDER", "OpenAI")), api_key=api_key,
        api_base=os.getenv("API_BASE", "https://dashscope.aliyuncs.com/compatible-mode/v1"), timeout=timeout,
        max_retries=0, verify_ssl=True,
        ssl_cert=os.getenv("AGENT_SSL_CERT") or os.getenv("SSL_CERT_FILE") or certifi.where(),
    )
    model = ModelRequestConfig(model=os.getenv("MODEL_NAME", "qwen-plus"), temperature=0.2, top_p=0.8, max_tokens=1800)
    return client, model
