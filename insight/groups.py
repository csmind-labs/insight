"""Finds the products a few words cover, such as every product with "lunch bag" in the name.

A group travels through a plan as ``*lunch bag*``, so a conversation stores two
words and not ninety product names.
"""
import re
from functools import lru_cache


def is_group(value):
    return len(value) > 2 and value[0] == value[-1] == "*"


def plain_word(word):
    """One form for one and many: mugs and mug, boxes and box, cherries and cherry."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and re.search(r"(x|sh|ch|ss)es$", word):
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def words(text):
    return tuple(plain_word(w) for w in re.findall(r"[a-z0-9]+", text.lower()))


@lru_cache(maxsize=8)
def index(products):
    """({word: how many products have it}, [(product, its words in order)])."""
    split, count = [(p, words(p)) for p in products], {}
    for _, own in split:
        for word in set(own):
            count[word] = count.get(word, 0) + 1
    return count, split


def matching(group, products):
    """The products a group covers: those with its words side by side, or failing that, anywhere in the name."""
    wanted, (_, split) = words(group), index(tuple(products))
    phrase = f" {' '.join(wanted)} "
    return [p for p, own in split if phrase in f" {' '.join(own)} "] or [p for p, own in split if set(wanted) <= set(own)]
