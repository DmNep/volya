import io
import os
import tempfile
import unittest

from volya import config
from volya.backends import AnthropicBackend, OpenAIBackend
from volya.loop import Agent
from volya.session import Session
from volya.ui import Console

from .fakeserver import FakeServer


class Base(unittest.TestCase):
    """Изолированный VOLYA_HOME и подставной сервер на каждый тест."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._env = dict(os.environ)
        for k in ("VOLYA_BASE_URL", "VOLYA_MODEL", "VOLYA_API_KEY", "VOLYA_PRICE"):
            os.environ.pop(k, None)
        for _, _, _, envs in config.PROVIDERS.values():      # ключи всех встроенных провайдеров
            for e in envs:
                os.environ.pop(e, None)
        os.environ["VOLYA_HOME"] = self.tmp.name
        self.addCleanup(self._restore)
        self.srv = FakeServer()
        self.addCleanup(self.srv.close)
        self.out = io.StringIO()
        self.console = Console(self.out)

    def _restore(self):
        os.environ.clear()
        os.environ.update(self._env)

    def anthropic_agent(self):
        be = AnthropicBackend("fake", "key", self.srv.url)
        return self._fast(Agent(be, self.console, Session(), backend_name="anthropic"))

    def openai_agent(self):
        be = OpenAIBackend(self.srv.url + "/v1", "fake")
        return self._fast(Agent(be, self.console, Session(), backend_name="local"))

    def _fast(self, agent):
        """Повторы без реальных пауз; паузы пишутся в agent.sleeps."""
        agent.retry_delays = ()
        agent.sleeps = []
        agent.sleep = agent.sleeps.append
        return agent
