"""Job-board adapters: public ATS job-board APIs and remote-job aggregators, behind the
JobBoardClient port (spec-multi-source-collection)."""

from app.adapters.job_boards.client import HttpJobBoardClient, from_settings

__all__ = ["HttpJobBoardClient", "from_settings"]
