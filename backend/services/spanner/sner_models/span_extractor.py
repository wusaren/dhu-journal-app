# encoding: utf-8
"""
Pure-PyTorch replacements for the two AllenNLP primitives used by SpanNER:

    allennlp.data.dataset_readers.dataset_utils  →  enumerate_spans()
    allennlp.modules.span_extractors             →  EndpointSpanExtractor

The behaviour intentionally mirrors AllenNLP 2.x so that pre-trained
checkpoints remain compatible (embedding weights map 1-to-1).
"""

from __future__ import annotations
from typing import List, Optional, Tuple

import torch
import torch.nn as nn


# ---------------------------------------------------------------------------
# enumerate_spans  (replaces allennlp.data.dataset_readers.dataset_utils)
# ---------------------------------------------------------------------------

def enumerate_spans(
    sentence: List,
    offset: int = 0,
    max_span_width: Optional[int] = None,
    min_span_width: int = 1,
) -> List[Tuple[int, int]]:
    """
    Enumerate all *inclusive* (start, end) token-index spans in `sentence`.

    Matches the behaviour of
    ``allennlp.data.dataset_readers.dataset_utils.enumerate_spans``.

    Parameters
    ----------
    sentence : list
        The tokens of the sentence (only its length matters here).
    offset : int
        Added to every index (useful when the sentence is a sub-sequence).
    max_span_width : int, optional
        Maximum number of tokens in a span (inclusive).  Defaults to the
        full sentence length.
    min_span_width : int
        Minimum number of tokens (inclusive).  Defaults to 1.

    Returns
    -------
    List[Tuple[int, int]]
        Inclusive (start, end) pairs, all within
        ``[offset, offset + len(sentence) - 1]``.
    """
    max_span_width = max_span_width or len(sentence)
    spans: List[Tuple[int, int]] = []
    for start in range(len(sentence)):
        for end in range(start, min(start + max_span_width, len(sentence))):
            if end - start + 1 >= min_span_width:
                spans.append((start + offset, end + offset))
    return spans


# ---------------------------------------------------------------------------
# bucket_values  (mirrors allennlp.nn.util.bucket_values)
# ---------------------------------------------------------------------------

def bucket_values(
    distances: torch.Tensor,
    num_identity_buckets: int = 4,
    num_total_buckets: int = 10,
) -> torch.Tensor:
    """
    Map non-negative integer distances to log-space bucket indices.

    * Values ``< num_identity_buckets`` map to themselves  (identity region).
    * Larger values map to exponentially-wider buckets.
    * All indices are clamped to ``[0, num_total_buckets - 1]``.

    This replicates ``allennlp.nn.util.bucket_values``.
    """
    # log2(distance + 1) gives exact index 0 for distance=0, 1 for dist=1, etc.
    logspace_index = (
        (distances.float() + 1).log2().floor().long()
        + (num_identity_buckets - 1)
    )
    use_identity = (distances < num_identity_buckets).long()
    use_buckets  = 1 - use_identity
    combined = use_identity * distances + use_buckets * logspace_index
    return combined.clamp(0, num_total_buckets - 1)


# ---------------------------------------------------------------------------
# EndpointSpanExtractor  (replaces allennlp.modules.span_extractors)
# ---------------------------------------------------------------------------

class EndpointSpanExtractor(nn.Module):
    """
    Extract span representations by concatenating the hidden states of the
    start and end tokens, with an optional learned span-width embedding.

    Replicates ``allennlp.modules.span_extractors.EndpointSpanExtractor``
    (same constructor signature, same output shape, same bucketing logic).

    Parameters
    ----------
    input_dim : int
        Dimensionality of each token's hidden state.
    combination : str, optional
        Comma-separated endpoint tokens.  ``'x'`` = start, ``'y'`` = end.
        Default ``'x,y'`` → output has dimensionality ``input_dim * 2``
        (plus the width-embedding dim if configured).
    num_width_embeddings : int, optional
        Vocabulary size of the span-width embedding table.  Set to
        ``max_span_width`` so that every possible span width gets its own
        (or bucketed) embedding.
    span_width_embedding_dim : int, optional
        Embedding dimension for span widths.
    bucket_widths : bool, optional
        If ``True``, map span widths to log-space buckets before looking them
        up in the embedding table (mirrors AllenNLP ``bucket_widths=True``).
    """

    def __init__(
        self,
        input_dim: int,
        combination: str = "x,y",
        num_width_embeddings: Optional[int] = None,
        span_width_embedding_dim: Optional[int] = None,
        bucket_widths: bool = False,
    ) -> None:
        super().__init__()
        self.input_dim = input_dim
        self.combination = combination
        self.bucket_widths = bucket_widths
        self._num_width_embeddings = num_width_embeddings

        self._span_width_embedding: Optional[nn.Embedding] = None
        if num_width_embeddings is not None and span_width_embedding_dim is not None:
            self._span_width_embedding = nn.Embedding(
                num_width_embeddings, span_width_embedding_dim
            )

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def get_output_dim(self) -> int:
        """Total output dimensionality per span."""
        n_endpoints = len(self.combination.split(","))
        dim = self.input_dim * n_endpoints
        if self._span_width_embedding is not None:
            dim += self._span_width_embedding.embedding_dim
        return dim

    # ------------------------------------------------------------------
    # forward
    # ------------------------------------------------------------------

    def forward(
        self,
        sequence_tensor: torch.Tensor,
        span_indices: torch.Tensor,
        sequence_mask: Optional[torch.Tensor] = None,
        span_indices_mask: Optional[torch.Tensor] = None,
    ) -> torch.Tensor:
        """
        Parameters
        ----------
        sequence_tensor : ``(batch, seq_len, input_dim)``
        span_indices    : ``(batch, n_spans, 2)``
            ``[..., 0]`` = inclusive start token index,
            ``[..., 1]`` = inclusive end   token index.

        Returns
        -------
        ``(batch, n_spans, output_dim)``
        """
        # Clamp to avoid out-of-bounds gathers on padding spans (index = 0)
        seq_len = sequence_tensor.size(1)
        span_starts = span_indices[..., 0].clamp(0, seq_len - 1)  # (batch, n_spans)
        span_ends   = span_indices[..., 1].clamp(0, seq_len - 1)  # (batch, n_spans)

        hidden_size = sequence_tensor.size(-1)

        # Expand indices for batched gather
        start_idx = span_starts.unsqueeze(-1).expand(*span_starts.shape, hidden_size)
        end_idx   = span_ends.unsqueeze(-1).expand(*span_ends.shape,   hidden_size)

        start_emb = sequence_tensor.gather(1, start_idx)  # (batch, n_spans, hidden)
        end_emb   = sequence_tensor.gather(1, end_idx)    # (batch, n_spans, hidden)

        # Build combined tensor according to combination string
        token_map = {"x": start_emb, "y": end_emb}
        parts = [token_map[p.strip()] for p in self.combination.split(",")]
        combined = torch.cat(parts, dim=-1)               # (batch, n_spans, hidden*n)

        # Append width embeddings (optional)
        if self._span_width_embedding is not None:
            widths = (span_ends - span_starts).clamp(min=0)  # (batch, n_spans)
            if self.bucket_widths:
                widths = bucket_values(
                    widths, num_total_buckets=self._num_width_embeddings
                )
            width_emb = self._span_width_embedding(widths)    # (batch, n_spans, emb)
            combined = torch.cat([combined, width_emb], dim=-1)

        return combined
