#!/usr/bin/env python3
"""
Kodi MCP Server

A Model Context Protocol server for interacting with Kodi media center.
Provides tools for querying media libraries, checking existing content,
and managing Kodi remotely.
"""

import json
import logging
import os
import sys
from typing import Any, Dict, List, Optional, Union
from urllib.parse import quote

import httpx
from mcp.server import Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.types import (
    Resource,
    Tool,
    TextContent,
    ImageContent,
    EmbeddedResource,
    LoggingLevel,
    ServerCapabilities,
    ToolsCapability,
    Prompt,
    PromptMessage,
    GetPromptResult
)
from pydantic import BaseModel, Field


# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kodi-mcp-server")

# Configuration from environment variables
KODI_HOST = os.getenv("KODI_HOST", "192.168.1.71")
KODI_PORT = int(os.getenv("KODI_PORT", "8080"))
KODI_USERNAME = os.getenv("KODI_USERNAME", "kodi")
KODI_PASSWORD = os.getenv("KODI_PASSWORD", "kodi")
KODI_TIMEOUT = int(os.getenv("KODI_TIMEOUT", "30"))
USE_HTTPS = os.getenv("USE_HTTPS", "false").lower() == "true"

# SOCKS5 proxy configuration
SOCKS5_HOST = os.getenv("SOCKS5_HOST")
SOCKS5_PORT = int(os.getenv("SOCKS5_PORT", "1080"))
SOCKS5_USERNAME = os.getenv("SOCKS5_USERNAME")
SOCKS5_PASSWORD = os.getenv("SOCKS5_PASSWORD")


class KodiMovie(BaseModel):
    """Model for Kodi movie data."""
    movieid: int
    title: str
    year: int = 0
    file: str = ""
    genre: List[str] = Field(default_factory=list)
    rating: float = 0.0
    runtime: int = 0
    plot: str = ""
    director: List[str] = Field(default_factory=list)
    cast: List[Dict[str, Any]] = Field(default_factory=list)
    playcount: int = 0


class KodiTVShow(BaseModel):
    """Model for Kodi TV show data."""
    tvshowid: int
    title: str
    year: int = 0
    genre: List[str] = Field(default_factory=list)
    rating: float = 0.0
    plot: str = ""
    episode: int = 0
    season: int = 0


class KodiEpisode(BaseModel):
    """Model for Kodi episode data."""
    episodeid: int
    title: str
    season: int
    episode: int
    file: str = ""
    tvshowid: int = 0
    showtitle: str = ""
    plot: str = ""
    rating: float = 0.0


class KodiAPI:
    """Kodi JSON-RPC API client."""
    
    def __init__(self):
        self.protocol = "https" if USE_HTTPS else "http"
        self.base_url = f"{self.protocol}://{KODI_HOST}:{KODI_PORT}/jsonrpc"
        self.timeout = KODI_TIMEOUT
        
        # Create auth tuple if credentials provided
        self.auth = None
        if KODI_USERNAME and KODI_PASSWORD:
            self.auth = (KODI_USERNAME, KODI_PASSWORD)
        
        # SOCKS5 proxy configuration
        self.proxy_url = None
        if SOCKS5_HOST:
            if SOCKS5_USERNAME and SOCKS5_PASSWORD:
                self.proxy_url = f"socks5://{SOCKS5_USERNAME}:{SOCKS5_PASSWORD}@{SOCKS5_HOST}:{SOCKS5_PORT}"
            else:
                self.proxy_url = f"socks5://{SOCKS5_HOST}:{SOCKS5_PORT}"
    
    async def _make_request(self, method: str, params: Optional[Dict] = None, use_socks5: bool = False) -> Dict[str, Any]:
        """Make a JSON-RPC request to Kodi."""
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "id": 1
        }
        
        if params:
            payload["params"] = params
        
        try:
            # Determine proxy settings for httpx 0.28+
            proxy = None
            if use_socks5 and self.proxy_url:
                proxy = self.proxy_url
            
            async with httpx.AsyncClient(timeout=self.timeout, proxy=proxy) as client:
                response = await client.post(
                    self.base_url,
                    json=payload,
                    auth=self.auth
                )
                response.raise_for_status()
                
                data = response.json()
                
                if "error" in data:
                    error_msg = data["error"].get("message", "Unknown error")
                    raise Exception(f"Kodi API error: {error_msg}")
                
                return data.get("result", {})
                
        except httpx.TimeoutException:
            proxy_info = " via SOCKS5 proxy" if use_socks5 and self.proxy_url else ""
            raise Exception(f"Timeout connecting to Kodi at {self.base_url}{proxy_info}")
        except httpx.ConnectError:
            proxy_info = " via SOCKS5 proxy" if use_socks5 and self.proxy_url else ""
            raise Exception(f"Cannot connect to Kodi at {self.base_url}{proxy_info}")
        except Exception as e:
            if "Kodi API error" in str(e):
                raise
            proxy_info = " via SOCKS5 proxy" if use_socks5 and self.proxy_url else ""
            raise Exception(f"Error communicating with Kodi{proxy_info}: {str(e)}")
    
    async def get_movies(self, properties: Optional[List[str]] = None, use_socks5: bool = False, actor: Optional[str] = None) -> List[KodiMovie]:
        """Get movies from Kodi library, optionally only those with a matching cast member."""
        if properties is None:
            properties = ["title", "year", "file", "genre", "rating", "runtime", "plot", "director", "playcount"]
        
        params = {
            "properties": properties,
            "sort": {"order": "ascending", "method": "title"}
        }
        
        if actor:
            # Filter server-side; the cast list is only requested for the matches
            params["filter"] = {"field": "actor", "operator": "contains", "value": actor}
            if "cast" not in properties:
                params["properties"] = properties + ["cast"]
        
        result = await self._make_request("VideoLibrary.GetMovies", params, use_socks5)
        movies = result.get("movies", [])
        
        return [KodiMovie(**movie) for movie in movies]
    
    async def get_tv_shows(self, properties: Optional[List[str]] = None, use_socks5: bool = False) -> List[KodiTVShow]:
        """Get all TV shows from Kodi library."""
        if properties is None:
            properties = ["title", "year", "genre", "rating", "plot", "episode", "season"]
        
        params = {
            "properties": properties,
            "sort": {"order": "ascending", "method": "title"}
        }
        
        result = await self._make_request("VideoLibrary.GetTVShows", params, use_socks5)
        tvshows = result.get("tvshows", [])
        
        return [KodiTVShow(**show) for show in tvshows]
    
    async def get_episodes_with_watch_status(self, tvshow_id: int, season: Optional[int] = None, use_socks5: bool = False) -> List[Dict[str, Any]]:
        """Get episodes with watch status (playcount and lastplayed)."""
        properties = ["title", "season", "episode", "file", "tvshowid", "showtitle", "plot", "rating", "playcount", "lastplayed"]
        
        params = {
            "tvshowid": tvshow_id,
            "properties": properties,
            "sort": {"order": "ascending", "method": "episode"}
        }
        
        if season is not None:
            params["season"] = season
        
        result = await self._make_request("VideoLibrary.GetEpisodes", params, use_socks5)
        episodes = result.get("episodes", [])
        
        return episodes
    
    async def get_episodes(self, tvshow_id: int, season: Optional[int] = None, use_socks5: bool = False) -> List[KodiEpisode]:
        """Get episodes for a TV show."""
        properties = ["title", "season", "episode", "file", "tvshowid", "showtitle", "plot", "rating"]
        
        params = {
            "tvshowid": tvshow_id,
            "properties": properties,
            "sort": {"order": "ascending", "method": "episode"}
        }
        
        if season is not None:
            params["season"] = season
        
        result = await self._make_request("VideoLibrary.GetEpisodes", params, use_socks5)
        episodes = result.get("episodes", [])
        
        return [KodiEpisode(**episode) for episode in episodes]
    
    async def play_movie(self, movie_id: int, use_socks5: bool = False) -> bool:
        """Play a movie by ID."""
        params = {
            "item": {"movieid": movie_id}
        }
        
        await self._make_request("Player.Open", params, use_socks5)
        return True
    
    async def play_episode(self, episode_id: int, use_socks5: bool = False) -> bool:
        """Play an episode by ID."""
        params = {
            "item": {"episodeid": episode_id}
        }
        
        await self._make_request("Player.Open", params, use_socks5)
        return True
    
    async def get_active_players(self, use_socks5: bool = False) -> List[Dict[str, Any]]:
        """Get currently active players."""
        result = await self._make_request("Player.GetActivePlayers", use_socks5=use_socks5)
        return result if isinstance(result, list) else []
    
    async def pause_playback(self, player_id: int = 1, use_socks5: bool = False) -> bool:
        """Pause/unpause playback."""
        params = {"playerid": player_id}
        await self._make_request("Player.PlayPause", params, use_socks5)
        return True
    
    async def stop_playback(self, player_id: int = 1, use_socks5: bool = False) -> bool:
        """Stop playback."""
        params = {"playerid": player_id}
        await self._make_request("Player.Stop", params, use_socks5)
        return True
    
    async def get_tv_show_details(self, tvshow_id: int, use_socks5: bool = False) -> Dict[str, Any]:
        """Get detailed information about a TV show including file paths."""
        properties = ["title", "year", "genre", "rating", "plot", "episode", "season", "file", "art"]
        
        params = {
            "tvshowid": tvshow_id,
            "properties": properties
        }
        
        result = await self._make_request("VideoLibrary.GetTVShowDetails", params, use_socks5)
        return result.get("tvshowdetails", {})
    
    async def get_episode_details(self, episode_id: int, use_socks5: bool = False) -> Dict[str, Any]:
        """Get detailed information about an episode including file path."""
        properties = ["title", "season", "episode", "file", "tvshowid", "showtitle", "plot", "rating", "art"]
        
        params = {
            "episodeid": episode_id,
            "properties": properties
        }
        
        result = await self._make_request("VideoLibrary.GetEpisodeDetails", params, use_socks5)
        return result.get("episodedetails", {})
    
    async def scan_tv_show_directory(self, show_title: str, use_socks5: bool = False) -> Optional[str]:
        """Find and scan a specific TV show's directory."""
        # First, find the TV show
        tv_shows = await self.get_tv_shows(use_socks5=use_socks5)
        
        matching_show = None
        for show in tv_shows:
            if show_title.lower() in show.title.lower() or show.title.lower() in show_title.lower():
                matching_show = show
                break
        
        if not matching_show:
            return None
        
        # Get episodes to find the file path
        episodes = await self.get_episodes(matching_show.tvshowid, use_socks5=use_socks5)
        
        if not episodes or not episodes[0].file:
            return None
        
        # Extract directory path from episode file path
        import os
        episode_file = episodes[0].file
        # Go up two levels: episode file -> season folder -> show folder
        show_directory = os.path.dirname(os.path.dirname(episode_file))
        
        # Trigger scan for this specific directory
        await self.scan_library(show_directory, use_socks5=use_socks5)
        
        return show_directory
    
    async def scan_library(self, directory: Optional[str] = None, use_socks5: bool = False) -> bool:
        """Trigger a library scan."""
        params = {}
        if directory:
            params["directory"] = directory
        
        await self._make_request("VideoLibrary.Scan", params, use_socks5)
        return True
    
    async def clean_library(self, use_socks5: bool = False) -> bool:
        """Clean the library (remove orphaned entries)."""
        await self._make_request("VideoLibrary.Clean", use_socks5=use_socks5)
        return True
    
    async def set_episode_playcount(self, episode_id: int, playcount: int, use_socks5: bool = False) -> bool:
        """Set the playcount for an episode (0 = unwatched, 1+ = watched)."""
        params = {
            "episodeid": episode_id,
            "playcount": playcount
        }
        await self._make_request("VideoLibrary.SetEpisodeDetails", params, use_socks5)
        return True
    
    async def safe_delete(self, kind: str, item_id: int, action: str, season: Optional[int] = None,
                          timeout: float = 15.0, use_socks5: bool = False) -> Optional[Dict[str, Any]]:
        """Run the script.safe-delete add-on on the box and wait for its result.

        action "preview" only reports what would move; "delete" shows a Yes/No
        dialog on the TV and waits for the answer there.
        """
        import asyncio, uuid
        token = uuid.uuid4().hex[:12]
        params = [f"kind={kind}", f"id={item_id}", f"action={action}", f"token={token}"]
        if season is not None:
            params.append(f"season={season}")
        await self._make_request("Addons.ExecuteAddon",
                                 {"addonid": "script.safe-delete", "params": params, "wait": False}, use_socks5)
        label = f"Window(Home).Property(safedelete.{token})"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            await asyncio.sleep(0.5)
            value = (await self._make_request("XBMC.GetInfoLabels", {"labels": [label]}, use_socks5)).get(label)
            if value:
                return json.loads(value)
        return None

    async def set_movie_playcount(self, movie_id: int, playcount: int, use_socks5: bool = False) -> bool:
        """Set the playcount for a movie (0 = unwatched, 1+ = watched)."""
        params = {
            "movieid": movie_id,
            "playcount": playcount
        }
        await self._make_request("VideoLibrary.SetMovieDetails", params, use_socks5)
        return True


# Initialize Kodi API client
kodi = KodiAPI()

# Create MCP server instance
server = Server("kodi-mcp-server")

# Help text for prompts
KODI_HELP_TEXT = """I can help you manage your Kodi media center. Here are the available commands:

**SEARCH & FIND:**
- "Search for [movie/show title]" - Find movies or TV shows
- "Do I have [title]?" - Check if content exists in library
- "Show me action movies from 2023" - Search by genre/year
- "What movies do I have with [actor]?" - Search movies by actor
- "Show me unwatched comedies, best rated first" - Filter by watch status, sort and limit

**PLAYBACK:**
- "Play [movie title]" - Play a specific movie
- "Play Breaking Bad S1E1" - Play a specific episode
- "Play next unwatched episode of [show]" - Smart resume watching
- "Pause/Stop playback" - Control current playback
- "What's playing?" - Get playback status

**WATCH STATUS:**
- "Mark [show] as watched" - Mark entire show watched
- "Mark [show] Season 2 as unwatched" - Reset a season
- "Mark [movie] as watched" - Update movie status

**LIBRARY MANAGEMENT:**
- "Scan [show name] for new episodes" - Targeted scan (fast!)
- "Update library" - Full library scan
- "Show recently added" - Recent additions
- "Library stats" - Overview of your collection

**EPISODE DETAILS:**
- "Get details for [show] S1E4" - File path, rating, plot

All commands support remote access via SOCKS5 proxy - just mention "use SOCKS5" or "via proxy"."""


@server.list_prompts()
async def handle_list_prompts() -> list[Prompt]:
    """List available prompts."""
    return [
        Prompt(
            name="kodi-help",
            description="Get help with Kodi media center commands",
        ),
    ]


@server.get_prompt()
async def handle_get_prompt(name: str) -> GetPromptResult:
    """Get a specific prompt."""
    if name == "kodi-help":
        return GetPromptResult(
            messages=[
                PromptMessage(
                    role="user",
                    content=TextContent(type="text", text=KODI_HELP_TEXT),
                )
            ]
        )
    raise ValueError(f"Unknown prompt: {name}")


@server.list_tools()
async def handle_list_tools() -> List[Tool]:
    """List available tools."""
    return [
        Tool(
            name="search_movies",
            description="Search for movies in Kodi library by title, year, genre, or actor. Can filter to unwatched movies, sort by rating or year, and limits the number of results returned",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Movie title to search for"},
                    "year": {"type": "integer", "description": "Release year"},
                    "genre": {"type": "string", "description": "Genre to filter by"},
                    "actor": {"type": "string", "description": "Actor name to filter by (partial match, e.g. 'McCarthy')"},
                    "unwatched_only": {"type": "boolean", "description": "Only return movies that have not been watched (default: false)", "default": False},
                    "sort_by": {"type": "string", "enum": ["title", "rating", "year"], "description": "Sort order: title (A-Z), rating (highest first) or year (newest first). Default: title", "default": "title"},
                    "limit": {"type": "integer", "description": "Maximum number of movies to return (default: 50, 0 = no limit)", "default": 50},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": []
            }
        ),
        Tool(
            name="search_tv_shows", 
            description="Search for TV shows in Kodi library by title or genre",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "TV show title to search for"},
                    "genre": {"type": "string", "description": "Genre to filter by"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": []
            }
        ),
        Tool(
            name="check_movie_exists",
            description="Check if a specific movie exists in Kodi library",
            inputSchema={
                "type": "object", 
                "properties": {
                    "title": {"type": "string", "description": "Movie title"},
                    "year": {"type": "integer", "description": "Release year (optional)"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["title"]
            }
        ),
        Tool(
            name="check_tv_show_exists",
            description="Check if a TV show, season, or episode exists in Kodi library",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "TV show title"},
                    "season": {"type": "integer", "description": "Season number (optional)"},
                    "episode": {"type": "integer", "description": "Episode number (optional)"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["title"]
            }
        ),
        Tool(
            name="play_movie",
            description="Play a movie in Kodi by title and optional year",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Movie title"},
                    "year": {"type": "integer", "description": "Release year (optional for disambiguation)"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["title"]
            }
        ),
        Tool(
            name="play_episode",
            description="Play a TV episode in Kodi",
            inputSchema={
                "type": "object",
                "properties": {
                    "show_title": {"type": "string", "description": "TV show title"},
                    "season": {"type": "integer", "description": "Season number"},
                    "episode": {"type": "integer", "description": "Episode number"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["show_title", "season", "episode"]
            }
        ),
        Tool(
            name="control_playback",
            description="Control Kodi playback (pause, stop, or get status)",
            inputSchema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["pause", "stop", "status"],
                        "description": "Playback action to perform"
                    },
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["action"]
            }
        ),
        Tool(
            name="get_library_stats",
            description="Get overview statistics of Kodi media library",
            inputSchema={
                "type": "object",
                "properties": {
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": []
            }
        ),
        Tool(
            name="get_recently_added",
            description="Get recently added movies and TV episodes",
            inputSchema={
                "type": "object",
                "properties": {
                    "media_type": {
                        "type": "string",
                        "enum": ["movies", "episodes", "both"],
                        "description": "Type of media to retrieve",
                        "default": "both"
                    },
                    "limit": {
                        "type": "integer", 
                        "description": "Maximum number of items to return",
                        "default": 20
                    },
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": []
            }
        ),
        Tool(
            name="scan_tv_show",
            description="Scan a specific TV show directory for new episodes",
            inputSchema={
                "type": "object",
                "properties": {
                    "show_title": {"type": "string", "description": "TV show title to find and scan"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["show_title"]
            }
        ),
        Tool(
            name="play_next_unwatched",
            description="Find and play the next unwatched episode of a TV show",
            inputSchema={
                "type": "object",
                "properties": {
                    "show_title": {"type": "string", "description": "TV show title"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["show_title"]
            }
        ),
        Tool(
            name="get_episode_details",
            description="Get detailed information about a specific episode including file path",
            inputSchema={
                "type": "object",
                "properties": {
                    "show_title": {"type": "string", "description": "TV show title"},
                    "season": {"type": "integer", "description": "Season number"},
                    "episode": {"type": "integer", "description": "Episode number"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["show_title", "season", "episode"]
            }
        ),
        Tool(
            name="update_library",
            description="Trigger Kodi library scan for new content",
            inputSchema={
                "type": "object",
                "properties": {
                    "directory": {"type": "string", "description": "Specific directory to scan (optional)"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": []
            }
        ),
        Tool(
            name="set_watch_status",
            description="Mark episode(s), season(s), or entire TV show as watched or unwatched",
            inputSchema={
                "type": "object",
                "properties": {
                    "show_title": {"type": "string", "description": "TV show title"},
                    "season": {"type": "integer", "description": "Season number (optional - if omitted, applies to entire show)"},
                    "episode": {"type": "integer", "description": "Episode number (optional - if omitted, applies to entire season or show)"},
                    "watched": {"type": "boolean", "description": "True to mark as watched, False to mark as unwatched"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["show_title", "watched"]
            }
        ),
        Tool(
            name="delete_movie",
            description="Delete a movie from the Kodi library and disk. Two confirmations: call with confirm=false first and show the user the preview (files, size); only call with confirm=true after the user says yes. Kodi then shows a Yes/No dialog on the TV, answered with the remote. Files are moved to Media/_todelete (emptied by hand later), the library entry is removed.",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Movie title"},
                    "year": {"type": "integer", "description": "Release year (for disambiguation)"},
                    "confirm": {"type": "boolean", "description": "false (default): only show what would be deleted. true: start the deletion; only after the user explicitly confirmed the preview. Kodi then asks a second time on the TV screen.", "default": False},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["title"]
            }
        ),
        Tool(
            name="delete_episode",
            description="Delete one TV episode from the Kodi library and disk. Same two-step confirmation as delete_movie (preview first, then confirm=true after the user agrees, then Yes on the TV).",
            inputSchema={
                "type": "object",
                "properties": {
                    "show_title": {"type": "string", "description": "TV show title"},
                    "season": {"type": "integer", "description": "Season number"},
                    "episode": {"type": "integer", "description": "Episode number"},
                    "confirm": {"type": "boolean", "description": "false (default): only show what would be deleted. true: start the deletion; only after the user explicitly confirmed the preview. Kodi then asks a second time on the TV screen.", "default": False},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["show_title", "season", "episode"]
            }
        ),
        Tool(
            name="delete_season",
            description="Delete a whole TV season from the Kodi library and disk. Same two-step confirmation as delete_movie (preview first, then confirm=true after the user agrees, then Yes on the TV).",
            inputSchema={
                "type": "object",
                "properties": {
                    "show_title": {"type": "string", "description": "TV show title"},
                    "season": {"type": "integer", "description": "Season number"},
                    "confirm": {"type": "boolean", "description": "false (default): only show what would be deleted. true: start the deletion; only after the user explicitly confirmed the preview. Kodi then asks a second time on the TV screen.", "default": False},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["show_title", "season"]
            }
        ),
        Tool(
            name="set_movie_watch_status",
            description="Mark a movie as watched or unwatched",
            inputSchema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Movie title"},
                    "year": {"type": "integer", "description": "Release year (optional for disambiguation)"},
                    "watched": {"type": "boolean", "description": "True to mark as watched, False to mark as unwatched"},
                    "use_socks5": {"type": "boolean", "description": "Use SOCKS5 proxy for this request (default: false)", "default": False}
                },
                "required": ["title", "watched"]
            }
        )
    ]


def fuzzy_match(search_term: str, target: str, threshold: float = 0.6) -> bool:
    """Simple fuzzy string matching."""
    search_lower = search_term.lower()
    target_lower = target.lower()
    
    # Exact match
    if search_lower == target_lower:
        return True
    
    # Contains match
    if search_lower in target_lower:
        return True
    
    # Simple similarity check
    words_search = set(search_lower.split())
    words_target = set(target_lower.split())
    
    if words_search and words_target:
        intersection = len(words_search.intersection(words_target))
        union = len(words_search.union(words_target))
        similarity = intersection / union
        return similarity >= threshold
    
    return False


def format_runtime(seconds: int) -> str:
    """Format a Kodi runtime (reported in seconds) as e.g. '1h 41m'."""
    if not seconds:
        return "Unknown"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


@server.call_tool()
async def handle_call_tool(name: str, arguments: Dict[str, Any]) -> List[TextContent]:
    """Handle tool calls."""
    try:
        if name == "search_movies":
            return await search_movies_tool(arguments)
        elif name == "search_tv_shows":
            return await search_tv_shows_tool(arguments)
        elif name == "check_movie_exists":
            return await check_movie_exists_tool(arguments)
        elif name == "check_tv_show_exists":
            return await check_tv_show_exists_tool(arguments)
        elif name == "play_movie":
            return await play_movie_tool(arguments)
        elif name == "play_episode":
            return await play_episode_tool(arguments)
        elif name == "control_playback":
            return await control_playback_tool(arguments)
        elif name == "get_library_stats":
            return await get_library_stats_tool(arguments)
        elif name == "get_recently_added":
            return await get_recently_added_tool(arguments)
        elif name == "update_library":
            return await update_library_tool(arguments)
        elif name == "play_next_unwatched":
            return await play_next_unwatched_tool(arguments)
        elif name == "scan_tv_show":
            return await scan_tv_show_tool(arguments)
        elif name == "get_episode_details":
            return await get_episode_details_tool(arguments)
        elif name == "set_watch_status":
            return await set_watch_status_tool(arguments)
        elif name == "set_movie_watch_status":
            return await set_movie_watch_status_tool(arguments)
        elif name in ("delete_movie", "delete_episode", "delete_season"):
            return await delete_tool(name, arguments)
        else:
            raise ValueError(f"Unknown tool: {name}")
            
    except Exception as e:
        logger.error(f"Error in tool {name}: {str(e)}")
        return [TextContent(type="text", text=f"Error: {str(e)}")]


async def search_movies_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Search for movies in Kodi library."""
    title_search = arguments.get("title", "").strip()
    year_search = arguments.get("year")
    genre_search = arguments.get("genre", "").strip().lower()
    actor_search = arguments.get("actor", "").strip()
    unwatched_only = bool(arguments.get("unwatched_only", False))
    sort_by = arguments.get("sort_by") or "title"
    limit = arguments.get("limit")
    limit = 50 if limit is None else int(limit)
    use_socks5 = arguments.get("use_socks5", False)
    
    if sort_by not in ("title", "rating", "year"):
        return [TextContent(type="text", text="Error: sort_by must be 'title', 'rating' or 'year'.")]
    
    movies = await kodi.get_movies(use_socks5=use_socks5, actor=actor_search or None)
    
    if not movies and not actor_search:
        return [TextContent(type="text", text="No movies found in Kodi library.")]
    
    # Filter movies based on search criteria
    filtered_movies = []
    
    for movie in movies:
        # Title matching
        title_match = True
        if title_search:
            title_match = fuzzy_match(title_search, movie.title)
        
        # Year matching
        year_match = True
        if year_search:
            year_match = movie.year == year_search
        
        # Genre matching
        genre_match = True
        if genre_search:
            genre_match = any(genre_search in genre.lower() for genre in movie.genre)
        
        # Watch status matching
        watched_match = True
        if unwatched_only:
            watched_match = movie.playcount == 0
        
        if title_match and year_match and genre_match and watched_match:
            filtered_movies.append(movie)
    
    if not filtered_movies:
        search_terms = []
        if title_search:
            search_terms.append(f"title: '{title_search}'")
        if year_search:
            search_terms.append(f"year: {year_search}")
        if genre_search:
            search_terms.append(f"genre: '{genre_search}'")
        if actor_search:
            search_terms.append(f"actor: '{actor_search}'")
        if unwatched_only:
            search_terms.append("unwatched only")
        
        if not search_terms:
            return [TextContent(type="text", text="No movies found in Kodi library.")]
        
        return [TextContent(
            type="text", 
            text=f"No movies found matching {', '.join(search_terms)}."
        )]
    
    # Sort (movies arrive from Kodi sorted by title)
    if sort_by == "rating":
        filtered_movies.sort(key=lambda m: m.rating, reverse=True)
    elif sort_by == "year":
        filtered_movies.sort(key=lambda m: m.year, reverse=True)
    
    # Limit
    total_found = len(filtered_movies)
    if limit > 0 and total_found > limit:
        filtered_movies = filtered_movies[:limit]
    
    # Format results
    if len(filtered_movies) < total_found:
        result_text = (
            f"Found {total_found} movie(s), showing the first {len(filtered_movies)} sorted by {sort_by}. "
            f"Narrow the search or raise `limit` to see more:\n\n"
        )
    else:
        result_text = f"Found {total_found} movie(s):\n\n"
    
    for movie in filtered_movies:
        genres = ", ".join(movie.genre) if movie.genre else "Unknown"
        directors = ", ".join(movie.director) if movie.director else "Unknown"
        
        result_text += f"**{movie.title}** ({movie.year})\n"
        result_text += f"  • Genres: {genres}\n"
        result_text += f"  • Director(s): {directors}\n"
        if actor_search:
            matched_cast = [
                f"{member.get('name', '')} as {member['role']}" if member.get("role") else member.get("name", "")
                for member in movie.cast
                if actor_search.lower() in member.get("name", "").lower()
            ]
            if matched_cast:
                result_text += f"  • Cast: {', '.join(matched_cast)}\n"
        result_text += f"  • Rating: {movie.rating}/10\n"
        result_text += f"  • Runtime: {format_runtime(movie.runtime)}\n"
        result_text += f"  • Watched: {'Yes' if movie.playcount > 0 else 'No'}\n"
        if movie.file:
            result_text += f"  • File: {movie.file}\n"
        result_text += "\n"
    
    return [TextContent(type="text", text=result_text)]


async def search_tv_shows_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Search for TV shows in Kodi library."""
    title_search = arguments.get("title", "").strip()
    genre_search = arguments.get("genre", "").strip().lower()
    use_socks5 = arguments.get("use_socks5", False)
    
    tv_shows = await kodi.get_tv_shows(use_socks5=use_socks5)
    
    if not tv_shows:
        return [TextContent(type="text", text="No TV shows found in Kodi library.")]
    
    # Filter TV shows based on search criteria
    filtered_shows = []
    
    for show in tv_shows:
        # Title matching
        title_match = True
        if title_search:
            title_match = fuzzy_match(title_search, show.title)
        
        # Genre matching
        genre_match = True
        if genre_search:
            genre_match = any(genre_search in genre.lower() for genre in show.genre)
        
        if title_match and genre_match:
            filtered_shows.append(show)
    
    if not filtered_shows:
        search_terms = []
        if title_search:
            search_terms.append(f"title: '{title_search}'")
        if genre_search:
            search_terms.append(f"genre: '{genre_search}'")
        
        return [TextContent(
            type="text",
            text=f"No TV shows found matching {', '.join(search_terms)}."
        )]
    
    # Format results
    result_text = f"Found {len(filtered_shows)} TV show(s):\n\n"
    
    for show in filtered_shows:
        genres = ", ".join(show.genre) if show.genre else "Unknown"
        
        result_text += f"**{show.title}** ({show.year})\n"
        result_text += f"  • Genres: {genres}\n"
        result_text += f"  • Rating: {show.rating}/10\n"
        result_text += f"  • Episodes: {show.episode}\n"
        result_text += f"  • Seasons: {show.season}\n"
        result_text += "\n"
    
    return [TextContent(type="text", text=result_text)]


async def check_movie_exists_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Check if a specific movie exists in Kodi library."""
    title = arguments.get("title", "").strip()
    year = arguments.get("year")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not title:
        return [TextContent(type="text", text="Error: Movie title is required.")]
    
    movies = await kodi.get_movies(use_socks5=use_socks5)
    
    # Find matching movies
    matching_movies = []
    
    for movie in movies:
        title_match = fuzzy_match(title, movie.title)
        year_match = year is None or movie.year == year
        
        if title_match and year_match:
            matching_movies.append(movie)
    
    if not matching_movies:
        search_text = f"'{title}'"
        if year:
            search_text += f" ({year})"
        return [TextContent(type="text", text=f"Movie {search_text} not found in Kodi library.")]
    
    if len(matching_movies) == 1:
        movie = matching_movies[0]
        result_text = f"✅ **{movie.title}** ({movie.year}) found in library!\n\n"
        result_text += f"  • File: {movie.file}\n"
        if movie.genre:
            result_text += f"  • Genres: {', '.join(movie.genre)}\n"
        result_text += f"  • Rating: {movie.rating}/10\n"
        result_text += f"  • Runtime: {format_runtime(movie.runtime)}\n"
    else:
        result_text = f"Found {len(matching_movies)} movies matching '{title}':\n\n"
        for movie in matching_movies:
            result_text += f"  • **{movie.title}** ({movie.year}) - {movie.file}\n"
    
    return [TextContent(type="text", text=result_text)]


async def check_tv_show_exists_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Check if a TV show, season, or episode exists in Kodi library."""
    title = arguments.get("title", "").strip()
    season_num = arguments.get("season")
    episode_num = arguments.get("episode")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not title:
        return [TextContent(type="text", text="Error: TV show title is required.")]
    
    tv_shows = await kodi.get_tv_shows(use_socks5=use_socks5)
    
    # Find matching TV show
    matching_show = None
    for show in tv_shows:
        if fuzzy_match(title, show.title):
            matching_show = show
            break
    
    if not matching_show:
        return [TextContent(type="text", text=f"TV show '{title}' not found in Kodi library.")]
    
    # If only checking for show existence
    if season_num is None and episode_num is None:
        result_text = f"✅ **{matching_show.title}** ({matching_show.year}) found in library!\n\n"
        result_text += f"  • Total episodes: {matching_show.episode}\n"
        result_text += f"  • Total seasons: {matching_show.season}\n"
        if matching_show.genre:
            result_text += f"  • Genres: {', '.join(matching_show.genre)}\n"
        result_text += f"  • Rating: {matching_show.rating}/10\n"
        
        return [TextContent(type="text", text=result_text)]
    
    # Get episodes for detailed checking
    episodes = await kodi.get_episodes(matching_show.tvshowid, use_socks5=use_socks5)
    
    if season_num is not None:
        season_episodes = [ep for ep in episodes if ep.season == season_num]
        
        if not season_episodes:
            return [TextContent(
                type="text",
                text=f"Season {season_num} of '{matching_show.title}' not found in library."
            )]
        
        if episode_num is not None:
            # Check specific episode
            episode = next((ep for ep in season_episodes if ep.episode == episode_num), None)
            
            if episode:
                result_text = f"✅ **{matching_show.title}** S{season_num:02d}E{episode_num:02d} found!\n\n"
                result_text += f"  • Episode: {episode.title}\n"
                result_text += f"  • File: {episode.file}\n"
                result_text += f"  • Rating: {episode.rating}/10\n"
            else:
                result_text = f"Episode {episode_num} of season {season_num} of '{matching_show.title}' not found."
        else:
            # Check entire season
            result_text = f"✅ Season {season_num} of **{matching_show.title}** found!\n\n"
            result_text += f"  • Episodes in season: {len(season_episodes)}\n"
            result_text += f"  • Episode range: {min(ep.episode for ep in season_episodes)}-{max(ep.episode for ep in season_episodes)}\n"
    
    return [TextContent(type="text", text=result_text)]


async def get_library_stats_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Get overview statistics of Kodi media library."""
    use_socks5 = arguments.get("use_socks5", False)
    
    try:
        movies = await kodi.get_movies(use_socks5=use_socks5)
        tv_shows = await kodi.get_tv_shows(use_socks5=use_socks5)
        
        # Calculate total episodes
        total_episodes = 0
        for show in tv_shows:
            total_episodes += show.episode
        
        # Calculate genres distribution for movies
        movie_genres = {}
        for movie in movies:
            for genre in movie.genre:
                movie_genres[genre] = movie_genres.get(genre, 0) + 1
        
        # Calculate genres distribution for TV shows
        tv_genres = {}
        for show in tv_shows:
            for genre in show.genre:
                tv_genres[genre] = tv_genres.get(genre, 0) + 1
        
        result_text = "📊 **Kodi Library Statistics**\n\n"
        result_text += f"**Movies:** {len(movies)}\n"
        result_text += f"**TV Shows:** {len(tv_shows)}\n"
        result_text += f"**Total Episodes:** {total_episodes}\n\n"
        
        if movie_genres:
            result_text += "**Top Movie Genres:**\n"
            sorted_movie_genres = sorted(movie_genres.items(), key=lambda x: x[1], reverse=True)
            for genre, count in sorted_movie_genres[:5]:
                result_text += f"  • {genre}: {count}\n"
            result_text += "\n"
        
        if tv_genres:
            result_text += "**Top TV Show Genres:**\n"
            sorted_tv_genres = sorted(tv_genres.items(), key=lambda x: x[1], reverse=True)
            for genre, count in sorted_tv_genres[:5]:
                result_text += f"  • {genre}: {count}\n"
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error getting library statistics: {str(e)}")]


async def get_recently_added_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Get recently added movies and TV episodes."""
    media_type = arguments.get("media_type", "both")
    limit = arguments.get("limit", 20)
    use_socks5 = arguments.get("use_socks5", False)
    
    result_text = "📅 **Recently Added Content**\n\n"
    
    try:
        if media_type in ["movies", "both"]:
            # Get recently added movies
            params = {
                "properties": ["title", "year", "file", "genre", "dateadded"],
                "sort": {"order": "descending", "method": "dateadded"},
                "limits": {"end": limit if media_type == "movies" else limit // 2}
            }
            
            result = await kodi._make_request("VideoLibrary.GetRecentlyAddedMovies", params, use_socks5)
            recent_movies = result.get("movies", [])
            
            if recent_movies:
                result_text += f"**Movies ({len(recent_movies)}):**\n"
                for movie in recent_movies:
                    title = movie.get("title", "Unknown")
                    year = movie.get("year", 0)
                    dateadded = movie.get("dateadded", "Unknown date")
                    genres = ", ".join(movie.get("genre", []))
                    
                    result_text += f"  • **{title}** ({year}) - {dateadded}\n"
                    if genres:
                        result_text += f"    Genres: {genres}\n"
                result_text += "\n"
        
        if media_type in ["episodes", "both"]:
            # Get recently added episodes
            params = {
                "properties": ["title", "season", "episode", "showtitle", "file", "dateadded"],
                "sort": {"order": "descending", "method": "dateadded"},
                "limits": {"end": limit if media_type == "episodes" else limit // 2}
            }
            
            result = await kodi._make_request("VideoLibrary.GetRecentlyAddedEpisodes", params, use_socks5)
            recent_episodes = result.get("episodes", [])
            
            if recent_episodes:
                result_text += f"**Episodes ({len(recent_episodes)}):**\n"
                for episode in recent_episodes:
                    title = episode.get("title", "Unknown")
                    showtitle = episode.get("showtitle", "Unknown Show")
                    season = episode.get("season", 0)
                    episode_num = episode.get("episode", 0)
                    dateadded = episode.get("dateadded", "Unknown date")
                    
                    result_text += f"  • **{showtitle}** S{season:02d}E{episode_num:02d}: {title} - {dateadded}\n"
        
        if "Movies" not in result_text and "Episodes" not in result_text:
            result_text += "No recently added content found."
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error getting recently added content: {str(e)}")]


async def update_library_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Trigger Kodi library scan for new content."""
    directory = arguments.get("directory")
    use_socks5 = arguments.get("use_socks5", False)
    
    try:
        await kodi.scan_library(directory, use_socks5=use_socks5)
        
        if directory:
            result_text = f"✅ Library scan started for directory: {directory}"
        else:
            result_text = "✅ Full library scan started. This may take a few minutes."
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error starting library scan: {str(e)}")]


async def play_movie_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Play a movie in Kodi."""
    title = arguments.get("title", "").strip()
    year = arguments.get("year")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not title:
        return [TextContent(type="text", text="Error: Movie title is required.")]
    
    movies = await kodi.get_movies(use_socks5=use_socks5)
    
    # Find matching movie
    matching_movies = []
    for movie in movies:
        title_match = fuzzy_match(title, movie.title)
        year_match = year is None or movie.year == year
        
        if title_match and year_match:
            matching_movies.append(movie)
    
    if not matching_movies:
        search_text = f"'{title}'"
        if year:
            search_text += f" ({year})"
        return [TextContent(type="text", text=f"Movie {search_text} not found in Kodi library.")]
    
    if len(matching_movies) > 1:
        result_text = f"Multiple movies found matching '{title}':\n\n"
        for i, movie in enumerate(matching_movies, 1):
            result_text += f"{i}. **{movie.title}** ({movie.year})\n"
        result_text += "\nPlease be more specific with year or exact title."
        return [TextContent(type="text", text=result_text)]
    
    # Play the movie
    movie = matching_movies[0]
    try:
        await kodi.play_movie(movie.movieid, use_socks5=use_socks5)
        result_text = f"🎬 Started playing **{movie.title}** ({movie.year})"
        return [TextContent(type="text", text=result_text)]
    except Exception as e:
        return [TextContent(type="text", text=f"Error starting playback: {str(e)}")]


async def play_episode_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Play a TV episode in Kodi."""
    show_title = arguments.get("show_title", "").strip()
    season = arguments.get("season")
    episode = arguments.get("episode")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not show_title or season is None or episode is None:
        return [TextContent(type="text", text="Error: Show title, season, and episode are required.")]
    
    tv_shows = await kodi.get_tv_shows(use_socks5=use_socks5)
    
    # Find matching TV show
    matching_show = None
    for show in tv_shows:
        if fuzzy_match(show_title, show.title):
            matching_show = show
            break
    
    if not matching_show:
        return [TextContent(type="text", text=f"TV show '{show_title}' not found in Kodi library.")]
    
    # Get episodes and find the specific one
    episodes = await kodi.get_episodes(matching_show.tvshowid, use_socks5=use_socks5)
    target_episode = None
    
    for ep in episodes:
        if ep.season == season and ep.episode == episode:
            target_episode = ep
            break
    
    if not target_episode:
        return [TextContent(
            type="text",
            text=f"Episode S{season:02d}E{episode:02d} of '{matching_show.title}' not found in library."
        )]
    
    # Get detailed episode info for better debugging
    try:
        episode_details = await kodi.get_episode_details(target_episode.episodeid, use_socks5=use_socks5)
        file_path = episode_details.get('file', 'Unknown')
        
        # Play the episode
        await kodi.play_episode(target_episode.episodeid, use_socks5=use_socks5)
        
        result_text = f"🎬 Started playing **{matching_show.title}** S{season:02d}E{episode:02d}\n"
        result_text += f"**Episode:** {target_episode.title}\n"
        result_text += f"**File:** `{file_path}`\n"
        result_text += f"**Episode ID:** {target_episode.episodeid}"
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        # Provide detailed error information
        error_text = f"❌ Error playing episode:\n"
        error_text += f"**Show:** {matching_show.title}\n"
        error_text += f"**Episode:** S{season:02d}E{episode:02d} - {target_episode.title}\n"
        error_text += f"**Episode ID:** {target_episode.episodeid}\n"
        error_text += f"**Error:** {str(e)}\n\n"
        error_text += "**Troubleshooting:**\n"
        error_text += "- Check if the file exists and is accessible\n"
        error_text += "- Verify Kodi player permissions\n"
        error_text += "- Try playing directly in Kodi interface first"
        
        return [TextContent(type="text", text=error_text)]


async def control_playback_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Control Kodi playback."""
    action = arguments.get("action")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not action:
        return [TextContent(type="text", text="Error: Action is required.")]
    
    try:
        if action == "status":
            players = await kodi.get_active_players(use_socks5=use_socks5)
            if not players:
                return [TextContent(type="text", text="No active playback sessions.")]
            
            result_text = f"🎮 Active players: {len(players)}\n"
            for player in players:
                player_type = player.get("type", "unknown")
                player_id = player.get("playerid", "unknown")
                result_text += f"  • Player {player_id}: {player_type}\n"
            
            return [TextContent(type="text", text=result_text)]
        
        elif action == "pause":
            await kodi.pause_playback(use_socks5=use_socks5)
            return [TextContent(type="text", text="⏸️ Playback paused/resumed")]
        
        elif action == "stop":
            await kodi.stop_playback(use_socks5=use_socks5)
            return [TextContent(type="text", text="⏹️ Playback stopped")]
        
        else:
            return [TextContent(type="text", text=f"Unknown action: {action}")]
    
    except Exception as e:
        return [TextContent(type="text", text=f"Error controlling playback: {str(e)}")]


async def play_next_unwatched_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Find and play the next unwatched episode of a TV show."""
    show_title = arguments.get("show_title", "").strip()
    use_socks5 = arguments.get("use_socks5", False)
    
    if not show_title:
        return [TextContent(type="text", text="Error: TV show title is required.")]
    
    try:
        # First find the TV show
        tv_shows = await kodi.get_tv_shows(use_socks5=use_socks5)
        
        matching_show = None
        for show in tv_shows:
            if fuzzy_match(show_title, show.title):
                matching_show = show
                break
        
        if not matching_show:
            return [TextContent(type="text", text=f"TV show '{show_title}' not found in library.")]
        
        # Get all episodes with watch status
        episodes = await kodi.get_episodes_with_watch_status(matching_show.tvshowid, use_socks5=use_socks5)
        
        if not episodes:
            return [TextContent(type="text", text=f"No episodes found for '{matching_show.title}'.")]
        
        # Find the next unwatched episode
        next_unwatched = None
        last_watched = None
        
        for episode in sorted(episodes, key=lambda x: (x.get('season', 0), x.get('episode', 0))):
            playcount = episode.get('playcount', 0)
            
            if playcount > 0:
                last_watched = episode
            else:
                # This is an unwatched episode
                if next_unwatched is None:
                    next_unwatched = episode
                break
        
        if next_unwatched is None:
            if last_watched:
                return [TextContent(
                    type="text", 
                    text=f"🎬 All episodes of **{matching_show.title}** have been watched!\n\n"
                         f"**Last watched:** S{last_watched.get('season', 0):02d}E{last_watched.get('episode', 0):02d} - {last_watched.get('title', 'Unknown')}"
                )]
            else:
                return [TextContent(type="text", text=f"No episode watch data available for '{matching_show.title}'.")]
        
        # Play the next unwatched episode
        episode_id = next_unwatched['episodeid']
        season = next_unwatched.get('season', 0)
        episode_num = next_unwatched.get('episode', 0)
        episode_title = next_unwatched.get('title', 'Unknown')
        
        try:
            await kodi.play_episode(episode_id, use_socks5=use_socks5)
            
            result_text = f"🎬 Playing next unwatched episode of **{matching_show.title}**:\n\n"
            result_text += f"**S{season:02d}E{episode_num:02d}:** {episode_title}\n"
            result_text += f"**File:** `{next_unwatched.get('file', 'Unknown')}`\n"
            
            if last_watched:
                result_text += f"\n**Previously watched:** S{last_watched.get('season', 0):02d}E{last_watched.get('episode', 0):02d} - {last_watched.get('title', 'Unknown')}"
            
            return [TextContent(type="text", text=result_text)]
            
        except Exception as e:
            error_text = f"❌ Found next unwatched episode but failed to play:\n"
            error_text += f"**Episode:** S{season:02d}E{episode_num:02d} - {episode_title}\n"
            error_text += f"**Error:** {str(e)}"
            return [TextContent(type="text", text=error_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error finding next unwatched episode: {str(e)}")]


async def scan_tv_show_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Scan a specific TV show directory for new episodes."""
    show_title = arguments.get("show_title", "").strip()
    use_socks5 = arguments.get("use_socks5", False)
    
    if not show_title:
        return [TextContent(type="text", text="Error: TV show title is required.")]
    
    try:
        scanned_directory = await kodi.scan_tv_show_directory(show_title, use_socks5=use_socks5)
        
        if scanned_directory:
            result_text = f"✅ Started scanning **{show_title}** directory:\n`{scanned_directory}`\n\nThis will scan only the specific show folder, not the entire library."
        else:
            result_text = f"❌ Could not find TV show '{show_title}' in library or unable to determine directory path."
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error scanning TV show directory: {str(e)}")]


async def get_episode_details_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Get detailed information about a specific episode."""
    show_title = arguments.get("show_title", "").strip()
    season = arguments.get("season")
    episode = arguments.get("episode")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not show_title or season is None or episode is None:
        return [TextContent(type="text", text="Error: Show title, season, and episode are required.")]
    
    try:
        # First find the TV show
        tv_shows = await kodi.get_tv_shows(use_socks5=use_socks5)
        
        matching_show = None
        for show in tv_shows:
            if fuzzy_match(show_title, show.title):
                matching_show = show
                break
        
        if not matching_show:
            return [TextContent(type="text", text=f"TV show '{show_title}' not found in library.")]
        
        # Get all episodes for the show
        episodes = await kodi.get_episodes(matching_show.tvshowid, use_socks5=use_socks5)
        
        # Find the specific episode
        target_episode = None
        for ep in episodes:
            if ep.season == season and ep.episode == episode:
                target_episode = ep
                break
        
        if not target_episode:
            return [TextContent(
                type="text",
                text=f"Episode S{season:02d}E{episode:02d} of '{matching_show.title}' not found in library."
            )]
        
        # Get detailed episode information
        episode_details = await kodi.get_episode_details(target_episode.episodeid, use_socks5=use_socks5)
        
        result_text = f"📺 **{matching_show.title}** S{season:02d}E{episode:02d}\n\n"
        result_text += f"**Title:** {episode_details.get('title', 'Unknown')}\n"
        result_text += f"**File Path:** `{episode_details.get('file', 'Unknown')}`\n"
        result_text += f"**Rating:** {episode_details.get('rating', 0)}/10\n"
        
        if episode_details.get('plot'):
            plot = episode_details['plot'][:200] + "..." if len(episode_details['plot']) > 200 else episode_details['plot']
            result_text += f"**Plot:** {plot}\n"
        
        result_text += f"**Episode ID:** {target_episode.episodeid} (for direct playback)\n"
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error getting episode details: {str(e)}")]


async def set_watch_status_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Mark episode(s), season(s), or entire TV show as watched or unwatched."""
    show_title = arguments.get("show_title", "").strip()
    season_num = arguments.get("season")
    episode_num = arguments.get("episode")
    watched = arguments.get("watched")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not show_title:
        return [TextContent(type="text", text="Error: TV show title is required.")]
    
    if watched is None:
        return [TextContent(type="text", text="Error: 'watched' parameter is required (true or false).")]
    
    playcount = 1 if watched else 0
    status_text = "watched" if watched else "unwatched"
    
    try:
        # Find the TV show
        tv_shows = await kodi.get_tv_shows(use_socks5=use_socks5)
        
        matching_show = None
        for show in tv_shows:
            if fuzzy_match(show_title, show.title):
                matching_show = show
                break
        
        if not matching_show:
            return [TextContent(type="text", text=f"TV show '{show_title}' not found in library.")]
        
        # Get all episodes for the show
        episodes = await kodi.get_episodes(matching_show.tvshowid, use_socks5=use_socks5)
        
        if not episodes:
            return [TextContent(type="text", text=f"No episodes found for '{matching_show.title}'.")]
        
        # Filter episodes based on season/episode parameters
        target_episodes = []
        
        if episode_num is not None and season_num is not None:
            # Specific episode
            target_episodes = [ep for ep in episodes if ep.season == season_num and ep.episode == episode_num]
            scope_text = f"S{season_num:02d}E{episode_num:02d}"
        elif season_num is not None:
            # Entire season
            target_episodes = [ep for ep in episodes if ep.season == season_num]
            scope_text = f"Season {season_num}"
        else:
            # Entire show
            target_episodes = episodes
            scope_text = "all episodes"
        
        if not target_episodes:
            return [TextContent(type="text", text=f"No matching episodes found for {scope_text} of '{matching_show.title}'.")]
        
        # Update playcount for all target episodes
        updated_count = 0
        for ep in target_episodes:
            await kodi.set_episode_playcount(ep.episodeid, playcount, use_socks5=use_socks5)
            updated_count += 1
        
        emoji = "✅" if watched else "🔄"
        result_text = f"{emoji} Marked **{matching_show.title}** {scope_text} as {status_text}\n"
        result_text += f"**Episodes updated:** {updated_count}"
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error setting watch status: {str(e)}")]


async def set_movie_watch_status_tool(arguments: Dict[str, Any]) -> List[TextContent]:
    """Mark a movie as watched or unwatched."""
    title = arguments.get("title", "").strip()
    year = arguments.get("year")
    watched = arguments.get("watched")
    use_socks5 = arguments.get("use_socks5", False)
    
    if not title:
        return [TextContent(type="text", text="Error: Movie title is required.")]
    
    if watched is None:
        return [TextContent(type="text", text="Error: 'watched' parameter is required (true or false).")]
    
    playcount = 1 if watched else 0
    status_text = "watched" if watched else "unwatched"
    
    try:
        movies = await kodi.get_movies(use_socks5=use_socks5)
        
        # Find matching movie
        matching_movies = []
        for movie in movies:
            title_match = fuzzy_match(title, movie.title)
            year_match = year is None or movie.year == year
            
            if title_match and year_match:
                matching_movies.append(movie)
        
        if not matching_movies:
            search_text = f"'{title}'"
            if year:
                search_text += f" ({year})"
            return [TextContent(type="text", text=f"Movie {search_text} not found in Kodi library.")]
        
        if len(matching_movies) > 1:
            result_text = f"Multiple movies found matching '{title}':\n\n"
            for i, movie in enumerate(matching_movies, 1):
                result_text += f"{i}. **{movie.title}** ({movie.year})\n"
            result_text += "\nPlease be more specific with year or exact title."
            return [TextContent(type="text", text=result_text)]
        
        # Update the movie
        movie = matching_movies[0]
        await kodi.set_movie_playcount(movie.movieid, playcount, use_socks5=use_socks5)
        
        emoji = "✅" if watched else "🔄"
        result_text = f"{emoji} Marked **{movie.title}** ({movie.year}) as {status_text}"
        
        return [TextContent(type="text", text=result_text)]
        
    except Exception as e:
        return [TextContent(type="text", text=f"Error setting movie watch status: {str(e)}")]


def _pick_one(items, wanted: str, title_of, year_of=None, year=None):
    """Exact title matches win over fuzzy ones; returns (match, candidates)."""
    pool = [i for i in items if year is None or year_of is None or year_of(i) == year]
    exact = [i for i in pool if title_of(i).lower() == wanted.lower()]
    found = exact or [i for i in pool if fuzzy_match(wanted, title_of(i))]
    return (found[0] if len(found) == 1 else None), found


def _format_safe_delete(r: Optional[Dict[str, Any]], waited_for_tv: bool) -> str:
    if r is None:
        return ("No answer from the safe-delete add-on on the box. "
                + ("The TV dialog closes by itself after 60 s without deleting anything. " if waited_for_tv else "")
                + "Check that script.safe-delete is installed and enabled.")
    if r.get("error"):
        return f"Not deleted: {r['error']}"
    moves = "\n".join(f"- `{src}`" for src, _ in r.get("moves", []))
    head = f"**{r['label']}**, {r['size']}, {r['library_entries']} library entr{'y' if r['library_entries'] == 1 else 'ies'}"
    status = r["status"]
    if status == "preview":
        return (f"Would delete {head}:\n{moves}\n\nThese move to `Media/_todelete` and leave the library. "
                "Ask the user to confirm; then call again with confirm=true, and Kodi asks once more on the TV.")
    if status == "declined":
        return f"Kept {head}: the deletion was declined (or timed out) on the TV. Nothing changed."
    if status == "deleted":
        return f"Deleted {head}: moved to `Media/_todelete` and removed from the library.\n{moves}"
    return json.dumps(r)


async def delete_tool(name: str, arguments: Dict[str, Any]) -> List[TextContent]:
    """delete_movie / delete_episode / delete_season through script.safe-delete."""
    use_socks5 = arguments.get("use_socks5", False)
    confirm = bool(arguments.get("confirm", False))
    season = arguments.get("season")

    if name == "delete_movie":
        title = arguments.get("title", "").strip()
        movies = await kodi.get_movies(properties=["title", "year", "file"], use_socks5=use_socks5)
        movie, found = _pick_one(movies, title, lambda m: m.title, lambda m: m.year, arguments.get("year"))
        if not movie:
            if not found:
                return [TextContent(type="text", text=f"Movie '{title}' not found in the library.")]
            names = "\n".join(f"- {m.title} ({m.year})" for m in found[:20])
            return [TextContent(type="text", text=f"Several movies match '{title}'; give the exact title and year:\n{names}")]
        kind, item_id, season = "movie", movie.movieid, None
    else:
        show_title = arguments.get("show_title", "").strip()
        shows = await kodi.get_tv_shows(properties=["title", "year"], use_socks5=use_socks5)
        show, found = _pick_one(shows, show_title, lambda s: s.title)
        if not show:
            if not found:
                return [TextContent(type="text", text=f"TV show '{show_title}' not found in the library.")]
            names = "\n".join(f"- {s.title} ({s.year})" for s in found[:20])
            return [TextContent(type="text", text=f"Several shows match '{show_title}'; give the exact title:\n{names}")]
        if name == "delete_season":
            kind, item_id = "season", show.tvshowid
        else:
            episodes = await kodi.get_episodes(show.tvshowid, season, use_socks5=use_socks5)
            ep = next((e for e in episodes if e.episode == arguments.get("episode")), None)
            if not ep:
                return [TextContent(type="text", text=f"{show.title} S{season:02d}E{arguments.get('episode'):02d} is not in the library.")]
            kind, item_id, season = "episode", ep.episodeid, None

    if not confirm:
        r = await kodi.safe_delete(kind, item_id, "preview", season, use_socks5=use_socks5)
        return [TextContent(type="text", text=_format_safe_delete(r, False))]
    r = await kodi.safe_delete(kind, item_id, "delete", season, timeout=75, use_socks5=use_socks5)
    return [TextContent(type="text", text=_format_safe_delete(r, True))]


async def main():
    """Main entry point for the server."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="kodi-mcp-server",
                server_version="1.4.0",
                capabilities=ServerCapabilities(
                    tools=ToolsCapability(listChanged=True)
                )
            ),
        )


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())


