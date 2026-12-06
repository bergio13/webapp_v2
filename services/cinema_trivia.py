"""Curated cinema facts, selected consistently for each UTC calendar day."""

from datetime import datetime, timezone

FACTS = (
    {
        "text": (
            "The first Academy Awards took place at Hollywood's Roosevelt Hotel on " "May 16, 1929."
        ),
        "source": "The Academy",
        "url": "https://www.oscars.org/oscars/ceremonies/1929",
    },
    {
        "text": (
            "Toy Story became the world's first computer-animated feature when it "
            "opened in 1995."
        ),
        "source": "Pixar",
        "url": "https://www.pixar.com/our-story",
    },
    {
        "text": (
            "Walt Disney received one full-sized Oscar and seven miniature ones "
            "for Snow White in 1939."
        ),
        "source": "The Academy",
        "url": "https://www.oscars.org/oscars/ceremonies/1939",
    },
    {
        "text": (
            "Hayao Miyazaki co-founded Studio Ghibli in 1985, years before "
            "Spirited Away won its Oscar."
        ),
        "source": "The Academy",
        "url": "https://www.oscars.org/collection-highlights/hayao-miyazaki?page=1",
    },
    {
        "text": "Wings was the very first film to win the Oscar now known as Best Picture.",
        "source": "The Academy",
        "url": "https://www.oscars.org/oscars/ceremonies/1929",
    },
    {
        "text": (
            "Toy Story was the first animated film to receive an Academy Award "
            "nomination for screenwriting."
        ),
        "source": "Pixar",
        "url": "https://www.pixar.com/our-story",
    },
    {
        "text": (
            "Shrek won Animated Feature at the 2002 Oscars, ahead of Monsters, "
            "Inc. and Jimmy Neutron."
        ),
        "source": "The Academy",
        "url": "https://www.oscars.org/oscars/ceremonies/2002",
    },
    {
        "text": (
            "The famous rocket in the Moon's eye comes from Georges Melies' A Trip "
            "to the Moon, made in 1902."
        ),
        "source": "BFI",
        "url": "https://www.bfi.org.uk/features/georges-melies-autobiography",
    },
    {
        "text": (
            "Janet Gaynor's 1929 acting Oscar recognised three films: 7th Heaven, "
            "Street Angel, and Sunrise."
        ),
        "source": "The Academy",
        "url": "https://www.oscars.org/oscars/ceremonies/1929",
    },
    {
        "text": (
            "Toy Story 2 was the first film created, mastered, and exhibited " "entirely digitally."
        ),
        "source": "Pixar",
        "url": "https://www.pixar.com/our-story",
    },
    {
        "text": (
            "Parasite won both Best Picture and International Feature Film at the "
            "2020 Academy Awards."
        ),
        "source": "The Academy",
        "url": "https://www.oscars.org/oscars/ceremonies/2020",
    },
    {
        "text": (
            "Spirited Away, released in Japan in 2001, went on to win the Academy "
            "Award for Animated Feature."
        ),
        "source": "The Academy",
        "url": "https://www.oscars.org/collection-highlights/hayao-miyazaki?page=1",
    },
)


def get_daily_trivia(day=None):
    """Return a fact for a date; production callers always use the current UTC day."""
    day = day if day is not None else datetime.now(timezone.utc).date()
    return FACTS[day.toordinal() % len(FACTS)].copy()
