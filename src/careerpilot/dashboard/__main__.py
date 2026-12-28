"""Starts Streamlit with CareerPilot's network lock already active."""

import careerpilot  # noqa: F401  Must come first: importing it sets the lock.

if __name__ == "__main__":
    from streamlit.web.cli import main

    main(prog_name="streamlit")
