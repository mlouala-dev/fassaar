"""Resolve the optional semantic cache without starting a model in preview mode."""

from threading import RLock

# One writer per desktop process. The index also holds a cross-process file lock.
_semantic_writer = RLock()


def resolve(args, text, candidates, *, definition=False):
    from .demand import coordinator
    from .selection import load_frequency_index

    if getattr(args, "semantic_mode", "off") == "off":
        return None
    d = coordinator(args, args.lexicon_db)
    with _semantic_writer:
        path = d.validate()
        if path and not args.prepare_only:
            d.prepare([(text, candidates)], load_frequency_index(args.frequency_list),
                      args.meanings_per_term)
    return path
