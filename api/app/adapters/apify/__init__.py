"""Apify adapters: the ProviderRunner port (REST API over httpx, no vendor SDK), the LinkedIn
ProviderSource mapping and the personal Naukri / Wellfound / Indeed mappings (spec-personal-sources)."""

from app.adapters.apify.indeed_source import ApifyIndeedSource
from app.adapters.apify.linkedin_source import SUPPORTED_ACTORS, ApifyLinkedInSource
from app.adapters.apify.personal_sources import ApifyNaukriSource, ApifyWellfoundSource
from app.adapters.apify.runner import ApifyProviderRunner, from_settings

__all__ = [
    "SUPPORTED_ACTORS",
    "ApifyIndeedSource",
    "ApifyLinkedInSource",
    "ApifyNaukriSource",
    "ApifyProviderRunner",
    "ApifyWellfoundSource",
    "from_settings",
]
