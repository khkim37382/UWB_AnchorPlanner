"""Small U-Net for wall-pixel segmentation.

Sized for the problem, not for ImageNet: grayscale in, one logit map
out, ~0.5M parameters — trains in minutes on Apple-silicon MPS with a
handful of sheets and still fits comfortably on CPU. torch imports are
local so the rest of the app never requires it.
"""
from __future__ import annotations


def torch_available() -> bool:
    try:
        import torch  # noqa: F401

        return True
    except ImportError:
        return False


def pick_device():
    import torch

    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def build_unet():
    """Construct the model. Import-guarded: call only after
    torch_available()."""
    import torch
    from torch import nn

    class _Block(nn.Module):
        def __init__(self, cin: int, cout: int):
            super().__init__()
            self.net = nn.Sequential(
                nn.Conv2d(cin, cout, 3, padding=1),
                nn.BatchNorm2d(cout),
                nn.ReLU(inplace=True),
                nn.Conv2d(cout, cout, 3, padding=1),
                nn.BatchNorm2d(cout),
                nn.ReLU(inplace=True),
            )

        def forward(self, x):
            return self.net(x)

    class UNet(nn.Module):
        def __init__(self, widths=(16, 32, 64, 128)):
            super().__init__()
            self.enc = nn.ModuleList()
            cin = 1
            for w in widths:
                self.enc.append(_Block(cin, w))
                cin = w
            self.pool = nn.MaxPool2d(2)
            self.dec = nn.ModuleList()
            self.up = nn.ModuleList()
            rev = list(reversed(widths))
            for skip_w, up_in in zip(rev[1:], rev[:-1]):
                self.up.append(nn.ConvTranspose2d(up_in, skip_w, 2, stride=2))
                self.dec.append(_Block(skip_w * 2, skip_w))
            self.head = nn.Conv2d(widths[0], 1, 1)

        def forward(self, x):
            skips = []
            for i, block in enumerate(self.enc):
                x = block(x)
                if i < len(self.enc) - 1:
                    skips.append(x)
                    x = self.pool(x)
            for up, dec, skip in zip(self.up, self.dec, reversed(skips)):
                x = up(x)
                x = dec(torch.cat([x, skip], dim=1))
            return self.head(x)

    return UNet()
