from __future__ import annotations

from typing import Any


class NativeMlflowPromptClient:
    """Adapter for switching the compatibility SDK to a future native registry."""

    backend_name = "mlflow"

    @classmethod
    def from_environment(cls) -> NativeMlflowPromptClient:
        return cls()

    def close(self) -> None:
        return None

    @staticmethod
    def register_prompt(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.register_prompt(*args, **kwargs)

    @staticmethod
    def load_prompt(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.load_prompt(*args, **kwargs)

    @staticmethod
    def search_prompts(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.search_prompts(*args, **kwargs)

    @staticmethod
    def set_prompt_alias(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.set_prompt_alias(*args, **kwargs)

    @staticmethod
    def delete_prompt_alias(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.delete_prompt_alias(*args, **kwargs)

    @staticmethod
    def set_prompt_tag(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.set_prompt_tag(*args, **kwargs)

    @staticmethod
    def get_prompt_tags(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.get_prompt_tags(*args, **kwargs)

    @staticmethod
    def delete_prompt_tag(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.delete_prompt_tag(*args, **kwargs)

    @staticmethod
    def set_prompt_version_tag(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.set_prompt_version_tag(*args, **kwargs)

    @staticmethod
    def delete_prompt_version_tag(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.delete_prompt_version_tag(*args, **kwargs)

    @staticmethod
    def set_prompt_model_config(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.set_prompt_model_config(*args, **kwargs)

    @staticmethod
    def delete_prompt_model_config(*args: Any, **kwargs: Any):
        import mlflow

        return mlflow.genai.delete_prompt_model_config(*args, **kwargs)
