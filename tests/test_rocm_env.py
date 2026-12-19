"""Installer stap 1 (19 dec): de stukken van torch.distributed die AMD's Windows-wheel weglaat, vult de studio nu zelf
aan. Een ACE-Step die de installer neerzet is de gewone, zonder de aanvulling die de test-pc in zijn eigen map had.

  venv_rocm python -m unittest tests.test_rocm_env   (vanuit de studiomap)
"""
import types
import unittest

from app import rocm_env


class FillDistributed(unittest.TestCase):
    def test_only_what_is_missing(self):
        own = object()
        dist = types.SimpleNamespace(is_available=own, get_rank=own)  # half there, like AMD's wheel
        added = rocm_env.fill_distributed(dist)
        self.assertEqual(sorted(added), ["barrier", "destroy_process_group", "get_world_size", "is_initialized"])
        self.assertIs(dist.is_available, own)  # what the wheel has stays its own
        self.assertIs(dist.get_rank, own)
        self.assertFalse(dist.is_initialized())
        self.assertEqual(dist.get_world_size(), 1)
        self.assertEqual(dist.get_world_size(group=None), 1)
        self.assertIsNone(dist.barrier())
        self.assertIsNone(dist.destroy_process_group())

    def test_empty_module_gets_a_single_gpu(self):
        dist = types.ModuleType("fake_distributed")
        rocm_env.fill_distributed(dist)
        self.assertFalse(dist.is_available())
        self.assertEqual(dist.get_rank(), 0)
        self.assertEqual(rocm_env.fill_distributed(dist), [])  # a second time adds nothing

    def test_acestep_cleanup_runs(self):
        """ACE-Step's own cleanup (llm_inference._cleanup_torch_distributed_state) asks exactly this."""
        import torch.distributed as dist
        self.assertTrue(all(hasattr(dist, name) for name in rocm_env.SINGLE_GPU))
        if dist.is_available() and dist.is_initialized():
            dist.destroy_process_group()


if __name__ == "__main__":
    unittest.main()
