import gpuswap
from gpuswap.ajustes import Ajustes


def test_version():
    assert gpuswap.__version__
    assert Ajustes().puerto == 8095
