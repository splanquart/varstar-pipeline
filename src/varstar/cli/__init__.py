"""Command line (``varstar …``): the composition root of the application.

- ``launcher``: start-up, standard library only; says what is missing when the commands cannot be loaded;
- ``app``: the Typer commands (French messages);
- ``bootstrap``: the only place where adapters are instantiated and given to the use cases.
"""


def app() -> None:
    """Entry point of the ``varstar`` command. Nothing is imported before the call: a missing library must
    not stop Python before ``launcher`` can report it."""
    from .launcher import main
    main()
