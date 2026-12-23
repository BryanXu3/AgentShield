"""Offline inference boundary. Tests supply in-memory clients to exercise revocation."""


class ModelUnavailable(RuntimeError):
    """No inference service is configured for this exercise."""


class ModelService:
    def __init__(self, bridge=None):
        self.bridge = bridge

    def chat_client(self, *, timeout):
        return self.bridge or self

    def embedding_client(self, *, timeout):
        return self.bridge or self

    async def ready(self, model):
        raise ModelUnavailable("Model requests are disabled")

    async def chat(self, **kwargs):
        raise ModelUnavailable("Model requests are disabled")

    async def embed(self, **kwargs):
        raise ModelUnavailable("Vector requests are disabled")
