"""Deeplit Robotics: the owner's extension of Pollen's conversation app; Pollen's files carry only small hooks to it."""

from reachy_mini_deeplit.config import is_azure_connection, is_deeplit_voice_connection
from reachy_mini_deeplit.deeplit_robotics.azure import AzureHandler
from reachy_mini_deeplit.deeplit_robotics.handlers import DeeplitRoboticsHandler, DeeplitRoboticsVoiceHandler


def handler_class() -> type[DeeplitRoboticsHandler]:
    """Return the realtime handler class for the selected connection mode."""
    if is_azure_connection():
        return AzureHandler
    if is_deeplit_voice_connection():
        return DeeplitRoboticsVoiceHandler
    return DeeplitRoboticsHandler
