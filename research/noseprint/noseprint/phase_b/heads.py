"""Metric-learning heads and losses. Plain PyTorch, no third-party re-ID code."""

import math

import torch
import torch.nn.functional as F
from torch import nn


class GeM(nn.Module):
    """Generalised mean pooling over a [B, C, H, W] map; p is learned (GeneralizedMeanPoolingP)."""

    def __init__(self, p=3.0, eps=1e-6):
        super().__init__()
        self.p = nn.Parameter(torch.tensor(float(p)))
        self.eps = eps

    def forward(self, x):
        return x.clamp(min=self.eps).pow(self.p).mean(dim=(-2, -1)).pow(1.0 / self.p)


class BNNeck(nn.Module):
    """BatchNorm without bias after the pooled feature (fast-reid's BN neck)."""

    def __init__(self, dim):
        super().__init__()
        self.bn = nn.BatchNorm1d(dim)
        self.bn.bias.requires_grad_(False)

    def forward(self, x):
        return self.bn(x)


class CosineClassifier(nn.Module):
    """Normalised-weight classifier with ArcFace, CosFace or circle margins.

    sub_centers > 1 gives sub-center ArcFace: each identity owns K prototypes and
    the logit is the maximum cosine over them, which tolerates mislabelled or
    low-quality photos within an identity.
    """

    def __init__(self, dim, classes, *, kind="arcface", scale=64.0, margin=0.35, sub_centers=1):
        super().__init__()
        if kind not in ("arcface", "cosface", "circle") or sub_centers < 1:
            raise ValueError("unknown margin kind or sub-centre count")
        self.kind, self.scale, self.margin = kind, float(scale), float(margin)
        self.classes, self.sub_centers = classes, sub_centers
        self.weight = nn.Parameter(torch.empty(classes * sub_centers, dim))
        nn.init.normal_(self.weight, std=0.01)

    def cosine(self, x):
        cos = F.linear(F.normalize(x), F.normalize(self.weight))
        if self.sub_centers > 1:
            cos = cos.view(-1, self.classes, self.sub_centers).max(dim=2).values
        return cos

    def forward(self, x, targets):
        cos = self.cosine(x).clamp(-1 + 1e-7, 1 - 1e-7)
        one_hot = F.one_hot(targets, self.classes).bool()
        if self.kind == "arcface":
            theta = torch.acos(cos)
            margin_cos = torch.cos(theta + self.margin)
            # Easy-margin safeguard: keep monotonic where theta + m exceeds pi.
            margin_cos = torch.where(theta + self.margin < math.pi, margin_cos, cos - self.margin * math.sin(self.margin))
            logits = torch.where(one_hot, margin_cos, cos) * self.scale
        elif self.kind == "cosface":
            logits = torch.where(one_hot, cos - self.margin, cos) * self.scale
        else:
            # Circle loss in its classification form (Sun et al. 2020), as in fast-reid's CircleSoftmax.
            # The adaptive weights are constants for the gradient, as in the reference.
            alpha_p = (1 + self.margin - cos.detach()).clamp(min=0)
            alpha_n = (cos.detach() + self.margin).clamp(min=0)
            delta_p, delta_n = 1 - self.margin, self.margin
            positive = alpha_p * (cos - delta_p) * self.scale
            negative = alpha_n * (cos - delta_n) * self.scale
            logits = torch.where(one_hot, positive, negative)
        return logits


def cross_entropy_smoothed(logits, targets, epsilon=0.1):
    return F.cross_entropy(logits, targets, label_smoothing=epsilon)


def batch_hard_triplet(features, targets, margin=0.0, normalise=False):
    """Hardest positive / hardest negative per anchor; soft-margin when margin is 0."""
    if normalise:
        features = F.normalize(features)
    distances = torch.cdist(features, features)
    same = targets[:, None] == targets[None, :]
    eye = torch.eye(len(targets), dtype=torch.bool, device=targets.device)
    positive = distances.masked_fill(~same | eye, -1).max(dim=1).values
    negative = distances.masked_fill(same, float("inf")).min(dim=1).values
    valid = torch.isfinite(negative) & (positive >= 0)
    if not valid.any():
        return features.sum() * 0
    positive, negative = positive[valid], negative[valid]
    if margin > 0:
        return F.relu(positive - negative + margin).mean()
    return F.softplus(positive - negative).mean()


def pairwise_circle_loss(features, targets, margin=0.35, gamma=64.0):
    """Pair-wise circle loss on normalised features, reduced per anchor.

    Matches fast-reid's CircleLoss as configured by the Pet-ReID-IMAG recipe
    (margin 0.35, gamma 64): for every anchor the positive and negative logits
    are log-sum-exp'd over that anchor's own row and the soft-plus is averaged
    over anchors. Anchors with no positive or no negative in the batch are
    skipped rather than contributing a near-zero term.
    """
    features = F.normalize(features)
    sim = features @ features.T
    same = targets[:, None] == targets[None, :]
    eye = torch.eye(len(targets), dtype=torch.bool, device=targets.device)
    positive_mask, negative_mask = same & ~eye, ~same
    valid = positive_mask.any(dim=1) & negative_mask.any(dim=1)
    if not valid.any():
        return features.sum() * 0
    sim, positive_mask, negative_mask = sim[valid], positive_mask[valid], negative_mask[valid]
    alpha_p = (1 + margin - sim).clamp(min=0).detach()
    alpha_n = (sim + margin).clamp(min=0).detach()
    logit_p = (-gamma * alpha_p * (sim - (1 - margin))).masked_fill(~positive_mask, float("-inf"))
    logit_n = (gamma * alpha_n * (sim - margin)).masked_fill(~negative_mask, float("-inf"))
    return F.softplus(torch.logsumexp(logit_p, dim=1) + torch.logsumexp(logit_n, dim=1)).mean()


class ProjectionHead(nn.Module):
    """Small head trained on cached frozen features: linear or one hidden layer."""

    def __init__(self, in_dim, out_dim, hidden=0, dropout=0.0):
        super().__init__()
        layers = []
        if hidden:
            layers += [nn.Linear(in_dim, hidden), nn.BatchNorm1d(hidden), nn.GELU(), nn.Dropout(dropout)]
            in_dim = hidden
        layers += [nn.Linear(in_dim, out_dim), nn.BatchNorm1d(out_dim)]
        self.net = nn.Sequential(*layers)

    def forward(self, x):
        return self.net(x)
