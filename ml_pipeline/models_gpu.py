"""
GPU PyTorch architectures (strictly OCR-feature-based, ONNX-exportable) for PaperSeek:
  1. ResidualDocumentClassifierNet: Dual-branch (n-gram + structural) gated Residual MLP
     for 4-class classification (Aadhar, TC, Samagra, Marksheet).
  2. LineSequenceClassifierNet: Dual-branch (context n-gram + bbox/layout) Residual MLP
     for structured Aadhar / Samagra line/row classification.
"""
from __future__ import annotations

import torch
import torch.nn as nn


class GatedResidualBlock(nn.Module):
    def __init__(self, dim: int, dropout: float = 0.25) -> None:
        super().__init__()
        self.norm = nn.LayerNorm(dim)
        self.fc1 = nn.Linear(dim, dim * 2)
        self.act = nn.GELU()
        self.drop = nn.Dropout(dropout)
        self.fc2 = nn.Linear(dim * 2, dim)
        self.gate = nn.Sequential(nn.Linear(dim, dim), nn.Sigmoid())

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.norm(x)
        h = self.fc2(self.drop(self.act(self.fc1(h))))
        return x + h * self.gate(x)


class ResidualDocumentClassifierNet(nn.Module):
    """
    Accepts float32 tensor of shape (N, feat_dim=3624) where:
      - x[:, :struct_offset]  : hashed word/char n-gram TF vector (3584-d)
      - x[:, struct_offset:]  : standardized domain/fuzzy/layout vector (40-d)
    Outputs uncalibrated logits (N, 4) for {Aadhar, TC, Samagra, Marksheet}.
    """

    def __init__(
        self,
        feat_dim: int = 3624,
        struct_offset: int = 3584,
        num_classes: int = 4,
        hidden_dim: int = 256,
        num_blocks: int = 2,
        dropout: float = 0.30,
    ) -> None:
        super().__init__()
        self.struct_offset = struct_offset
        struct_dim = feat_dim - struct_offset

        self.ngram_branch = nn.Sequential(
            nn.Dropout(min(0.25, dropout * 0.6)),
            nn.Linear(struct_offset, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        struct_h = max(64, hidden_dim // 2)
        self.struct_branch = nn.Sequential(
            nn.Linear(struct_dim, struct_h),
            nn.LayerNorm(struct_h),
            nn.GELU(),
            nn.Dropout(dropout * 0.5),
        )
        fused_dim = hidden_dim + struct_h
        self.fuse_norm = nn.LayerNorm(fused_dim)
        self.blocks = nn.ModuleList(
            [GatedResidualBlock(fused_dim, dropout=dropout) for _ in range(num_blocks)]
        )
        self.head = nn.Sequential(
            nn.LayerNorm(fused_dim),
            nn.Dropout(dropout * 0.5),
            nn.Linear(fused_dim, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_ng = x[:, : self.struct_offset]
        x_st = x[:, self.struct_offset :]
        h = torch.cat([self.ngram_branch(x_ng), self.struct_branch(x_st)], dim=-1)
        h = self.fuse_norm(h)
        for blk in self.blocks:
            h = blk(h)
        return self.head(h)


class LineSequenceClassifierNet(nn.Module):
    """
    Accepts float32 tensor of shape (M, feat_dim=304) where:
      - x[:, :struct_offset]  : hashed line + prev/next context n-gram vector (256-d)
      - x[:, struct_offset:]  : standardized bbox/position/pattern vector (48-d)
    Outputs logits (M, num_classes).
    """

    def __init__(
        self,
        feat_dim: int = 304,
        struct_offset: int = 256,
        num_classes: int = 5,
        hidden_dim: int = 128,
        num_blocks: int = 2,
        dropout: float = 0.25,
    ) -> None:
        super().__init__()
        self.struct_offset = struct_offset
        struct_dim = feat_dim - struct_offset

        self.ngram_branch = nn.Sequential(
            nn.Linear(struct_offset, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        struct_h = max(48, hidden_dim // 2)
        self.struct_branch = nn.Sequential(
            nn.Linear(struct_dim, struct_h),
            nn.LayerNorm(struct_h),
            nn.GELU(),
            nn.Dropout(dropout * 0.5),
        )
        fused_dim = hidden_dim + struct_h
        self.blocks = nn.ModuleList(
            [GatedResidualBlock(fused_dim, dropout=dropout) for _ in range(num_blocks)]
        )
        self.head = nn.Sequential(
            nn.LayerNorm(fused_dim),
            nn.Linear(fused_dim, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_ng = x[:, : self.struct_offset]
        x_st = x[:, self.struct_offset :]
        h = torch.cat([self.ngram_branch(x_ng), self.struct_branch(x_st)], dim=-1)
        for blk in self.blocks:
            h = blk(h)
        return self.head(h)
