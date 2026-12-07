import gpuswap


def test_version():
    assert gpuswap.__version__
    assert gpuswap.PUERTO == 8095
