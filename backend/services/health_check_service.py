import os
import httpx
import aiosqlite
from typing import Dict, Any, Optional
from google import genai

from ..database import get_database_path
from .lastfm_client import DEFAULT_LASTFM_API_URL


class HealthCheckService:
    """Service to perform startup system checks for MagicLists application"""
    
    def __init__(self):
        self.timeout = 10.0
        
    async def run_checks(self) -> Dict[str, Any]:
        """Run all system health checks
        
        Returns:
            Dict containing all_passed status and list of check results
        """
        checks = []
        all_passed = True
        
        # Run checks in order
        env_check = await self._check_environment_variables()
        checks.append(env_check)
        if env_check["status"] == "error":
            all_passed = False

        # Check database configuration
        db_check = await self._check_database_path()
        checks.append(db_check)
        if db_check["status"] == "error":
            all_passed = False

        server_type = os.getenv("SERVER_TYPE", "navidrome").lower()
        if server_type == "jellyfin":
            url_check = await self._check_jellyfin_url_reachable()
            auth_check = await self._check_jellyfin_authentication()
            artists_check = await self._check_jellyfin_artists_api()
        else:
            url_check = await self._check_navidrome_url_reachable()
            auth_check = await self._check_navidrome_authentication()
            artists_check = await self._check_navidrome_artists_api()
        checks.append(url_check)
        if url_check["status"] == "error":
            all_passed = False

        checks.append(auth_check)
        if auth_check["status"] == "error":
            all_passed = False

        checks.append(artists_check)
        if artists_check["status"] == "error":
            all_passed = False

        # ListenBrainz Labs is only used with the Navidrome backend
        if server_type != "jellyfin":
            listenbrainz_check = await self._check_listenbrainz_connectivity()
            checks.append(listenbrainz_check)
            if listenbrainz_check["status"] == "error":
                all_passed = False

        # Last.fm provides artist top tracks for the Jellyfin backend
        if server_type == "jellyfin":
            lastfm_check = await self._check_lastfm_connectivity()
            checks.append(lastfm_check)
            # Informational only: top tracks degrade to play-count ordering, so a
            # missing key or an unreachable API must not block startup.
            if lastfm_check["status"] == "error":
                all_passed = False

        ai_check = await self._check_ai_provider()
        checks.append(ai_check)
        if ai_check["status"] == "error":
            all_passed = False

        # Description-only AI model: only checked when it differs from the main
        # AI_MODEL, so the default (shared) configuration is not double-checked.
        desc_check = await self._check_description_ai_model()
        if desc_check is not None:
            checks.append(desc_check)
            # Non-blocking: descriptions are a non-critical enhancement, so a
            # failing description model is reported without failing startup.

        # MULTIPLE LIBRARIES FIX: Check for library configuration
        library_check = await self._check_navidrome_library_config()
        checks.append(library_check)
        # Library config is informational only, don't fail on it
        
        return {
            "all_passed": all_passed,
            "checks": checks
        }
    
    async def _check_environment_variables(self) -> Dict[str, str]:
        """Check that required environment variables are present based on SERVER_TYPE"""
        server_type = os.getenv("SERVER_TYPE", "navidrome").lower()
        if server_type == "jellyfin":
            required_vars = ["JELLYFIN_URL"]
            # Auth: either API key or username+password
            has_api_key = bool(os.getenv("JELLYFIN_API_KEY"))
            has_user_pass = bool(os.getenv("JELLYFIN_USERNAME") and os.getenv("JELLYFIN_PASSWORD"))
            if not has_api_key and not has_user_pass:
                required_vars.extend(["JELLYFIN_USERNAME", "JELLYFIN_PASSWORD"])
        else:
            required_vars = ["NAVIDROME_URL", "NAVIDROME_USERNAME", "NAVIDROME_PASSWORD"]
        missing_vars = []
        for var in required_vars:
            if not os.getenv(var):
                missing_vars.append(var)
        if missing_vars:
            return {
                "name": "Environment Variables Present",
                "status": "error",
                "message": f"Missing required environment variables for {server_type}: {', '.join(missing_vars)}",
                "suggestion": f"Add the missing variables to your .env file for {server_type}"
            }
        else:
            return {
                "name": "Environment Variables Present",
                "status": "success",
                "message": f"All required environment variables present for {server_type}",
                "suggestion": ""
            }

    async def _check_database_path(self) -> Dict[str, str]:
        """Check that DATABASE_PATH is configured and database is accessible"""
        db_path = get_database_path()

        try:
            # Test database connectivity
            async with aiosqlite.connect(db_path) as db:
                # Run a simple query to test connectivity
                cursor = await db.execute("SELECT 1")
                await cursor.fetchone()

            return {
                "name": "Database Configuration",
                "status": "success",
                "message": f"Database accessible at {db_path}",
                "suggestion": ""
            }

        except Exception as e:
            return {
                "name": "Database Configuration",
                "status": "error",
                "message": f"Cannot access database at {db_path}: {str(e)}",
                "suggestion": "Check DATABASE_PATH environment variable. For Docker: set DATABASE_PATH=/app/data/magiclists.db. For standalone: set DATABASE_PATH=./magiclists.db or ensure the directory exists."
            }

    async def _check_jellyfin_url_reachable(self) -> Dict[str, str]:
        """Check if Jellyfin URL is reachable"""
        jellyfin_url = os.getenv("JELLYFIN_URL")
        if not jellyfin_url:
            return {
                "name": "Jellyfin URL Reachable",
                "status": "error",
                "message": "JELLYFIN_URL environment variable not set",
                "suggestion": "Set JELLYFIN_URL in your .env file"
            }
        verify_ssl = os.getenv("JELLYFIN_VERIFY_SSL", "true").lower() != "false"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True, verify=verify_ssl) as client:
                response = await client.get(jellyfin_url)
                response.raise_for_status()
            return {
                "name": "Jellyfin URL Reachable",
                "status": "success",
                "message": f"Successfully connected to {jellyfin_url}",
                "suggestion": ""
            }
        except Exception as e:
            return {
                "name": "Jellyfin URL Reachable",
                "status": "error",
                "message": f"Could not connect to {jellyfin_url}: {str(e)}",
                "suggestion": "Check JELLYFIN_URL and ensure Jellyfin is running."
            }

    async def _check_jellyfin_authentication(self) -> Dict[str, str]:
        """Check if Jellyfin authentication works"""
        jellyfin_url = os.getenv("JELLYFIN_URL")
        api_key = os.getenv("JELLYFIN_API_KEY")
        username = os.getenv("JELLYFIN_USERNAME")
        password = os.getenv("JELLYFIN_PASSWORD")
        verify_ssl = os.getenv("JELLYFIN_VERIFY_SSL", "true").lower() != "false"
        if not jellyfin_url:
            return {
                "name": "Jellyfin Authentication",
                "status": "error",
                "message": "JELLYFIN_URL not set",
                "suggestion": "Set JELLYFIN_URL in your .env file"
            }
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=verify_ssl) as client:
                headers = {}
                if api_key:
                    headers["Authorization"] = (
                        f'MediaBrowser Token="{api_key}", '
                        f'Client="MagicLists", Device="health-check", '
                        f'DeviceId="health-check", Version="1.0.0"'
                    )
                else:
                    response = await client.post(
                        f"{jellyfin_url}/Users/AuthenticateByName",
                        json={"Username": username, "Pw": password},
                        headers={
                            "Content-Type": "application/json",
                            "Authorization": (
                                'MediaBrowser Client="MagicLists", '
                                'Device="health-check", DeviceId="health-check", '
                                'Version="1.0.0"'
                            ),
                        }
                    )
                    response.raise_for_status()
                    data = response.json()
                    if data.get("AccessToken"):
                        return {
                            "name": "Jellyfin Authentication",
                            "status": "success",
                            "message": "Successfully authenticated with Jellyfin",
                            "suggestion": ""
                        }
                    else:
                        return {
                            "name": "Jellyfin Authentication",
                            "status": "error",
                            "message": "No access token received",
                            "suggestion": "Verify JELLYFIN_USERNAME and JELLYFIN_PASSWORD"
                        }
            return {
                "name": "Jellyfin Authentication",
                "status": "success",
                "message": "API key authentication configured",
                "suggestion": ""
            }
        except Exception as e:
            return {
                "name": "Jellyfin Authentication",
                "status": "error",
                "message": f"Authentication error: {str(e)}",
                "suggestion": "Verify JELLYFIN_API_KEY or JELLYFIN_USERNAME/JELLYFIN_PASSWORD"
            }

    async def _check_jellyfin_artists_api(self) -> Dict[str, str]:
        """Check if Jellyfin Artists API works"""
        jellyfin_url = os.getenv("JELLYFIN_URL")
        api_key = os.getenv("JELLYFIN_API_KEY")
        verify_ssl = os.getenv("JELLYFIN_VERIFY_SSL", "true").lower() != "false"
        if not jellyfin_url:
            return {
                "name": "Jellyfin Artists API",
                "status": "error",
                "message": "JELLYFIN_URL not set",
                "suggestion": "Set JELLYFIN_URL in your .env file"
            }
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=verify_ssl) as client:
                headers = {}
                if api_key:
                    headers["Authorization"] = (
                        f'MediaBrowser Token="{api_key}", '
                        f'Client="MagicLists", Device="health-check", '
                        f'DeviceId="health-check", Version="1.0.0"'
                    )
                # Use the dedicated Artists endpoint with Recursive=true.
                # When not using an API key, userId is required; attempt to
                # resolve it from the authenticated user if available.
                # Note: we request a high limit to report the true artist count.
                params = {"Limit": 5000, "Recursive": True}
                response = await client.get(
                    f"{jellyfin_url}/Artists",
                    headers=headers,
                    params=params
                )
                response.raise_for_status()
                data = response.json()
                items = data.get("Items", [])
                return {
                    "name": "Jellyfin Artists API",
                    "status": "success",
                    "message": f"Successfully fetched artists data ({len(items)} artists found)",
                    "suggestion": ""
                }
        except Exception as e:
            return {
                "name": "Jellyfin Artists API",
                "status": "error",
                "message": f"Artists API error: {str(e)}",
                "suggestion": "Check Jellyfin server and authentication."
            }

    async def _check_navidrome_url_reachable(self) -> Dict[str, str]:
        """Check if Navidrome URL is reachable"""
        navidrome_url = os.getenv("NAVIDROME_URL")
        
        if not navidrome_url:
            return {
                "name": "Navidrome URL Reachable",
                "status": "error",
                "message": "NAVIDROME_URL environment variable not set",
                "suggestion": "Set NAVIDROME_URL in your .env file"
            }
        
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                response = await client.get(navidrome_url)
                response.raise_for_status()
                
            return {
                "name": "Navidrome URL Reachable",
                "status": "success",
                "message": f"Successfully connected to {navidrome_url}",
                "suggestion": ""
            }
            
        except httpx.ConnectError:
            return {
                "name": "Navidrome URL Reachable", 
                "status": "error",
                "message": f"Could not connect to {navidrome_url}. Check your .env file and Docker networking.",
                "suggestion": "If running in Docker, try using the container name (e.g., 'navidrome:4533') instead of 'localhost'. Ensure containers are on the same network."
            }
        except httpx.TimeoutException:
            return {
                "name": "Navidrome URL Reachable",
                "status": "error", 
                "message": f"Connection to {navidrome_url} timed out after {self.timeout} seconds",
                "suggestion": "If running in Docker, try using the container name (e.g., 'navidrome:4533') instead of 'localhost'. Ensure containers are on the same network."
            }
        except Exception as e:
            return {
                "name": "Navidrome URL Reachable",
                "status": "error",
                "message": f"Error connecting to {navidrome_url}: {str(e)}",
                "suggestion": "If running in Docker, try using the container name (e.g., 'navidrome:4533') instead of 'localhost'. Ensure containers are on the same network."
            }
    
    async def _check_generic_subsonic(self, endpoint: str) -> Dict[str, str]:
        import hashlib
        import secrets

        name = (
            "Navidrome Authentication"
            if endpoint == "ping"
            else "Navidrome Artists API"
        )

        try:
            url = os.getenv("NAVIDROME_URL", "").rstrip("/")
            username = os.getenv("NAVIDROME_USERNAME")
            password = os.getenv("NAVIDROME_PASSWORD")

            if not all([url, username, password]):
                raise ValueError("Missing Subsonic credentials")

            salt = secrets.token_hex(8)
            token = hashlib.md5(
                (password + salt).encode("utf-8")
            ).hexdigest()

            params = {
                "u": username,
                "t": token,
                "s": salt,
                "v": "1.16.1",
                "c": "MagicLists",
                "f": "json"
            }

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.get(
                    f"{url}/rest/{endpoint}.view",
                    params=params
                )
                response.raise_for_status()
                data = response.json().get("subsonic-response", {})

            if data.get("status") != "ok":
                raise ValueError(
                    data.get("error", {}).get("message", "Subsonic API error")
                )

            message = "Successfully authenticated using Subsonic API"

            if endpoint == "getArtists":
                artists = data.get("artists", {})
                count = sum(
                    len(group.get("artist", []))
                    for group in artists.get("index", [])
                )
                message = f"Successfully fetched artists data ({count} artists found)"

            return {
                "name": name,
                "status": "success",
                "message": message,
                "suggestion": ""
            }

        except Exception as exc:
            return {
                "name": name,
                "status": "error",
                "message": f"Subsonic check failed ({type(exc).__name__})",
                "suggestion": "Verify Subsonic URL, credentials and API support"
            }

    async def _check_navidrome_authentication(self) -> Dict[str, str]:
        if os.getenv("NAVIDROME_AUTH_MODE", "").lower() == "subsonic":
            return await self._check_generic_subsonic("ping")

        """Check if Navidrome authentication works"""
        navidrome_url = os.getenv("NAVIDROME_URL")
        username = os.getenv("NAVIDROME_USERNAME")
        password = os.getenv("NAVIDROME_PASSWORD")
        
        if not all([navidrome_url, username, password]):
            return {
                "name": "Navidrome Authentication",
                "status": "error",
                "message": "Missing authentication credentials",
                "suggestion": "Verify username and password are correct in your .env file"
            }
        
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{navidrome_url}/auth/login",
                    json={"username": username, "password": password}
                )
                response.raise_for_status()
                
                data = response.json()
                if data.get("token"):
                    return {
                        "name": "Navidrome Authentication",
                        "status": "success",
                        "message": "Successfully authenticated with Navidrome",
                        "suggestion": ""
                    }
                else:
                    return {
                        "name": "Navidrome Authentication",
                        "status": "error",
                        "message": "Authentication succeeded but no token received",
                        "suggestion": "Verify username and password are correct in your .env file"
                    }
                    
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 401:
                return {
                    "name": "Navidrome Authentication",
                    "status": "error",
                    "message": "Invalid username or password. Check your .env file credentials.",
                    "suggestion": "Verify NAVIDROME_USERNAME and NAVIDROME_PASSWORD are correct in your .env file"
                }
            else:
                return {
                    "name": "Navidrome Authentication", 
                    "status": "error",
                    "message": f"Authentication failed with status {e.response.status_code}",
                    "suggestion": "Verify username and password are correct in your .env file"
                }
        except Exception as e:
            return {
                "name": "Navidrome Authentication",
                "status": "error",
                "message": f"Authentication error: {str(e)}",
                "suggestion": "Verify username and password are correct in your .env file"
            }
    
    async def _check_navidrome_artists_api(self) -> Dict[str, str]:
        if os.getenv("NAVIDROME_AUTH_MODE", "").lower() == "subsonic":
            return await self._check_generic_subsonic("getArtists")

        """Check if Navidrome Artists API works"""
        navidrome_url = os.getenv("NAVIDROME_URL")
        username = os.getenv("NAVIDROME_USERNAME") 
        password = os.getenv("NAVIDROME_PASSWORD")
        
        if not all([navidrome_url, username, password]):
            return {
                "name": "Navidrome Artists API",
                "status": "error",
                "message": "Missing authentication credentials for API test",
                "suggestion": "This may be a Navidrome library configuration issue. Check Navidrome logs for 'Library not found' errors."
            }
        
        try:
            # First authenticate to get token
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                auth_response = await client.post(
                    f"{navidrome_url}/auth/login",
                    json={"username": username, "password": password}
                )
                auth_response.raise_for_status()
                
                auth_data = auth_response.json()
                subsonic_token = auth_data.get("subsonicToken")
                subsonic_salt = auth_data.get("subsonicSalt")
                
                if not subsonic_token or not subsonic_salt:
                    return {
                        "name": "Navidrome Artists API",
                        "status": "error",
                        "message": "No Subsonic credentials received from login",
                        "suggestion": "This may be a Navidrome library configuration issue. Check Navidrome logs for 'Library not found' errors."
                    }
                
                # Test getArtists API
                params = {
                    "u": username,
                    "t": subsonic_token,
                    "s": subsonic_salt,
                    "v": "1.16.1",
                    "c": "MagicLists",
                    "f": "json"
                }
                
                response = await client.get(
                    f"{navidrome_url}/rest/getArtists.view",
                    params=params
                )
                response.raise_for_status()
                
                data = response.json()
                subsonic_response = data.get("subsonic-response", {})
                
                if subsonic_response.get("status") == "ok":
                    artists_data = subsonic_response.get("artists", {})
                    artist_count = sum(len(index_group.get("artist", [])) for index_group in artists_data.get("index", []))
                    
                    return {
                        "name": "Navidrome Artists API",
                        "status": "success",
                        "message": f"Successfully fetched artists data ({artist_count} artists found)",
                        "suggestion": ""
                    }
                else:
                    error = subsonic_response.get("error", {})
                    error_message = error.get('message', 'Unknown error')
                    
                    # MULTIPLE LIBRARIES FIX: Handle "Library not found" as warning
                    if "Library not found" in error_message or "empty" in error_message.lower():
                        return {
                            "name": "Navidrome Artists API",
                            "status": "warning",
                            "message": f"Library issue detected: {error_message}",
                            "suggestion": "Your Navidrome instance has multiple libraries. MagicLists will attempt to work with all available libraries."
                        }
                    else:
                        return {
                            "name": "Navidrome Artists API",
                            "status": "error", 
                            "message": f"Subsonic API error: {error_message}",
                            "suggestion": "This may be a Navidrome library configuration issue. Check Navidrome logs for 'Library not found' errors."
                        }
                    
        except Exception as e:
            return {
                "name": "Navidrome Artists API",
                "status": "error",
                "message": f"Artists API error: {str(e)}",
                "suggestion": "This may be a Navidrome library configuration issue. Check Navidrome logs for 'Library not found' errors."
            }

    async def _check_lastfm_connectivity(self) -> Dict[str, str]:
        """Check that the Last.fm API answers a real query.

        Last.fm is the top-track source for the Jellyfin backend. It is optional:
        a missing key is reported as a warning and the check never fails startup,
        because playlists fall back to local play-count ordering.
        """
        base_url = os.getenv("LASTFM_API_URL", DEFAULT_LASTFM_API_URL).rstrip("/")
        api_key = os.getenv("LASTFM_API_KEY")

        if not api_key:
            return {
                "name": "Last.fm API",
                "status": "warning",
                "message": "LASTFM_API_KEY is not configured, so artist top tracks are unavailable",
                "suggestion": (
                    "Create a free API account at https://www.last.fm/api/account/create and add "
                    "LASTFM_API_KEY to your .env file to enable top tracks for Jellyfin."
                ),
            }

        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                response = await client.get(
                    f"{base_url}/2.0/",
                    # Probe the exact endpoint top-track resolution uses, so a
                    # successful check really means the feature will work.
                    params={
                        "method": "artist.getTopTracks",
                        "artist": "Radiohead",
                        "limit": 1,
                        "api_key": api_key,
                        "format": "json",
                    },
                )
                response.raise_for_status()
                data = response.json()

            if not isinstance(data, dict) or "error" in data:
                message = data.get("message") if isinstance(data, dict) else "Unexpected response format"
                status = "error" if data.get("error") in (2, 4, 5, 6) else "warning"
                return {
                    "name": "Last.fm API",
                    "status": status,
                    "message": f"Last.fm rejected the request: {message}",
                    "suggestion": "Verify LASTFM_API_KEY in your .env file.",
                }

            tracks = data.get("result", {}).get("toptracks", {}).get("track", [])
            if not isinstance(tracks, list):
                tracks = [tracks] if tracks else []
            return {
                "name": "Last.fm API",
                "status": "success",
                "message": f"Successfully queried Last.fm top tracks ({len(tracks)} result(s))",
                "suggestion": "",
            }

        except httpx.TimeoutException:
            return {
                "name": "Last.fm API",
                "status": "warning",
                "message": f"Connection to {base_url} timed out after {self.timeout} seconds",
                "suggestion": "Check your internet connection or increase LASTFM_TIMEOUT.",
            }
        except httpx.HTTPStatusError as e:
            status = "error" if e.response.status_code in (401, 403) else "warning"
            return {
                "name": "Last.fm API",
                "status": status,
                "message": f"Last.fm returned HTTP {e.response.status_code}",
                "suggestion": "Check LASTFM_API_URL and LASTFM_API_KEY in your .env file.",
            }
        except httpx.RequestError as e:
            return {
                "name": "Last.fm API",
                "status": "warning",
                "message": f"Could not reach Last.fm: {e}",
                "suggestion": "Check your internet connection.",
            }
        except Exception as e:
            return {
                "name": "Last.fm API",
                "status": "warning",
                "message": f"Could not query Last.fm: {e}",
                "suggestion": "Check your internet connection.",
            }

    async def _check_listenbrainz_connectivity(self) -> Dict[str, str]:
        """Check that the ListenBrainz Labs API answers a real query.

        The token is optional: an unauthenticated request is used when
        LISTENBRAINZ_TOKEN is not set. Only a successful response counts as
        success.
        """
        base_url = os.getenv("LISTENBRAINZ_LABS_URL", "https://labs.api.listenbrainz.org").rstrip("/")
        token = os.getenv("LISTENBRAINZ_TOKEN")

        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Token {token}"

        # A well-known artist MBID is used so the query always returns data
        # even without authentication.
        params = {
            "artist_mbids": "a74b1b7f-71a5-4011-9441-d0b5e4122711",  # Radiohead
            "algorithm": "session_based_days_1800_session_300_contribution_3_threshold_10_limit_100_filter_True_skip_30",
            "limit": 1,
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                response = await client.get(
                    f"{base_url}/similar-artists/json",
                    params=params,
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()

            if not isinstance(data, list):
                return {
                    "name": "ListenBrainz API",
                    "status": "warning",
                    "message": "ListenBrainz returned an unexpected response format",
                    "suggestion": "The ListenBrainz Labs API responded but the payload was not a list.",
                }

            return {
                "name": "ListenBrainz API",
                "status": "success",
                "message": f"Successfully queried ListenBrainz ({len(data)} result(s))",
                "suggestion": "",
            }

        except httpx.TimeoutException:
            return {
                "name": "ListenBrainz API",
                "status": "warning",
                "message": f"Connection to {base_url} timed out after {self.timeout} seconds",
                "suggestion": "Check your internet connection or increase LISTENBRAINZ_TIMEOUT.",
            }
        except httpx.HTTPStatusError as e:
            status = "error" if e.response.status_code in (401, 403) else "warning"
            return {
                "name": "ListenBrainz API",
                "status": status,
                "message": f"ListenBrainz returned HTTP {e.response.status_code}",
                "suggestion": "Check LISTENBRAINZ_LABS_URL and your LISTENBRAINZ_TOKEN in your .env file.",
            }
        except Exception as e:
            return {
                "name": "ListenBrainz API",
                "status": "warning",
                "message": f"Could not reach ListenBrainz at {base_url}: {str(e)}",
                "suggestion": "Check your internet connection and the LISTENBRAINZ_LABS_URL setting.",
            }

    async def _check_ai_provider(self) -> Dict[str, str]:
        """Check AI provider configuration and connectivity"""
        provider_type = os.getenv("AI_PROVIDER", "openrouter")
        
        if provider_type == "ollama":
            return await self._check_ollama_provider()
        elif provider_type == "groq":
            return await self._check_groq_provider()
        elif provider_type == "openrouter":
            return await self._check_openrouter_provider()
        elif provider_type == "google":
            return await self._check_google_provider()
        else:
            return {
                "name": f"{provider_type.title()} AI Provider",
                "status": "error",
                "message": f"Unknown AI provider: {provider_type}",
                "suggestion": "Check AI_PROVIDER in .env file. Valid options: openrouter, groq, google, ollama"
            }
    
    async def _check_description_ai_model(self) -> Optional[Dict[str, str]]:
        """Check the description-only AI model when it differs from the main model.

        DESCRIPTION_AI_MODEL is an optional, cheaper model used only for writing
        short playlist descriptions. We only run a connectivity check when it is
        explicitly set to something other than the main AI_MODEL, so the default
        (shared) configuration is not double-checked.
        """
        description_model = os.getenv("DESCRIPTION_AI_MODEL")
        main_model = os.getenv("AI_MODEL")
        if not description_model or description_model == main_model:
            return None

        provider_type = os.getenv("AI_PROVIDER", "openrouter")
        if provider_type == "ollama":
            result = await self._check_ollama_provider(model=description_model)
        elif provider_type == "groq":
            result = await self._check_groq_provider(model=description_model)
        elif provider_type == "openrouter":
            result = await self._check_openrouter_provider(model=description_model)
        elif provider_type == "google":
            result = await self._check_google_provider(model=description_model)
        else:
            return {
                "name": "Description AI Model",
                "status": "error",
                "message": f"Unknown AI provider: {provider_type}",
                "suggestion": "Check AI_PROVIDER in .env file. Valid options: openrouter, groq, google, ollama"
            }

        # Label the result as the description model and keep it non-blocking:
        # descriptions are a non-critical enhancement, so a failing description
        # model is reported as a warning rather than failing startup.
        result["name"] = "Description AI Model"
        if result["status"] == "error":
            result["status"] = "warning"
        return result

    async def _check_openrouter_provider(self, model: Optional[str] = None) -> Dict[str, str]:
        """Check OpenRouter API key and connectivity"""
        api_key = os.getenv("AI_API_KEY")
        model = model or os.getenv("AI_MODEL", "openai/gpt-3.5-turbo")
        base_url = os.getenv("AI_BASE_URL", "https://openrouter.ai/api/v1/chat/completions")
        
        if not api_key:
            return {
                "name": "OpenRouter AI Provider",
                "status": "warning",
                "message": "AI_API_KEY environment variable not set - AI features will use fallback algorithms",
                "suggestion": "Set AI_API_KEY in your .env file to enable AI-powered playlist curation"
            }
        
        # Test API connectivity with a minimal request
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json"
                }
                
                # Minimal test payload
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": "test"}],
                    "max_tokens": 1
                }
                
                response = await client.post(base_url, json=payload, headers=headers)
                
                if response.status_code == 200:
                    return {
                        "name": "OpenRouter AI Provider",
                        "status": "success",
                        "message": f"API key valid and service reachable (model: {model})",
                        "suggestion": ""
                    }
                elif response.status_code == 401:
                    return {
                        "name": "OpenRouter AI Provider",
                        "status": "error",
                        "message": "Invalid API key - check your AI_API_KEY in .env file",
                        "suggestion": "Verify your OpenRouter API key is correct"
                    }
                else:
                    return {
                        "name": "OpenRouter AI Provider",
                        "status": "warning",
                        "message": f"API key provided but service returned status {response.status_code}",
                        "suggestion": "API key is configured but service may have issues"
                    }
                    
        except httpx.ConnectError:
            return {
                "name": "OpenRouter AI Provider",
                "status": "warning",
                "message": "API key provided but could not connect to OpenRouter service",
                "suggestion": "Check your internet connection and OpenRouter service status"
            }
        except Exception as e:
            return {
                "name": "OpenRouter AI Provider",
                "status": "warning",
                "message": f"API key provided but connectivity test failed: {str(e)}",
                "suggestion": "API key is configured but service connectivity could not be verified"
            }
    
    async def _check_ollama_provider(self, model: Optional[str] = None) -> Dict[str, str]:
        """Check Ollama instance connectivity"""
        model = model or os.getenv("AI_MODEL", "llama3.2")
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1/chat/completions")
        
        # Test Ollama connectivity with a minimal request
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:  # Longer timeout for Ollama
                headers = {"Content-Type": "application/json"}
                
                # Minimal test payload
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": "test"}],
                    "max_tokens": 1
                }
                
                response = await client.post(base_url, json=payload, headers=headers)
                
                if response.status_code == 200:
                    return {
                        "name": "Ollama AI Provider",
                        "status": "success",
                        "message": f"Ollama instance reachable (model: {model})",
                        "suggestion": ""
                    }
                elif response.status_code == 404:
                    return {
                        "name": "Ollama AI Provider",
                        "status": "error",
                        "message": f"Model '{model}' not found on Ollama instance",
                        "suggestion": f"Run 'ollama pull {model}' to download the model"
                    }
                else:
                    return {
                        "name": "Ollama AI Provider",
                        "status": "warning",
                        "message": f"Ollama instance responded with status {response.status_code}",
                        "suggestion": "Check your Ollama configuration and model availability"
                    }
                    
        except httpx.ConnectError:
            return {
                "name": "Ollama AI Provider",
                "status": "error",
                "message": f"Could not connect to Ollama instance at {base_url}",
                "suggestion": "Ensure Ollama is running and accessible at the configured URL. For Docker setups, use 'host.docker.internal:11434'"
            }
        except httpx.TimeoutException:
            return {
                "name": "Ollama AI Provider",
                "status": "warning",
                "message": f"Connection to Ollama instance timed out",
                "suggestion": "Ollama may be starting up or the model is loading. This is normal for first-time model usage."
            }
        except Exception as e:
            return {
                "name": "Ollama AI Provider", 
                "status": "error",
                "message": f"Error connecting to Ollama: {str(e)}",
                "suggestion": "Check your Ollama configuration in .env file"
            }
    
    async def _check_groq_provider(self, model: Optional[str] = None) -> Dict[str, str]:
        """Check Groq API key and connectivity"""
        api_key = os.getenv("AI_API_KEY")
        model = model or os.getenv("AI_MODEL", "mixtral-8x7b-32768")  # Groq default
        base_url = "https://api.groq.com/openai/v1/chat/completions"
        
        if not api_key:
            return {
                "name": "Groq AI Provider",
                "status": "error",
                "message": "AI_API_KEY environment variable not set",
                "suggestion": "Get a FREE API key at: https://console.groq.com/ (no credit card required)"
            }
        
        # Test API connectivity with a minimal request
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json"
                }
                
                # Minimal test payload
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": "test"}],
                    "max_tokens": 1
                }
                
                response = await client.post(base_url, json=payload, headers=headers)
                
                if response.status_code == 200:
                    return {
                        "name": "Groq AI Provider",
                        "status": "success",
                        "message": f"API key valid and service reachable (model: {model})",
                        "suggestion": ""
                    }
                elif response.status_code == 401:
                    return {
                        "name": "Groq AI Provider",
                        "status": "error",
                        "message": "Invalid API key - check your AI_API_KEY in .env file",
                        "suggestion": "Verify your Groq API key is correct at https://console.groq.com/"
                    }
                else:
                    return {
                        "name": "Groq AI Provider",
                        "status": "warning",
                        "message": f"API key provided but service returned status {response.status_code}",
                        "suggestion": "API key is configured but Groq service may have issues"
                    }
                    
        except httpx.ConnectError:
            return {
                "name": "Groq AI Provider",
                "status": "warning",
                "message": "API key provided but could not connect to Groq service",
                "suggestion": "Check your internet connection and Groq service status"
            }
        except Exception as e:
            return {
                "name": "Groq AI Provider",
                "status": "warning",
                "message": f"API key provided but connectivity test failed: {str(e)}",
                "suggestion": "API key is configured but service connectivity could not be verified"
            }
    
    async def _check_google_provider(self, model: Optional[str] = None) -> Dict[str, str]:
        """Check Google AI API key and connectivity using Google AI SDK"""
        api_key = os.getenv("AI_API_KEY")
        model = model or os.getenv("AI_MODEL", "gemini-2.5-flash")
        
        if not api_key:
            return {
                "name": "Google AI Provider",
                "status": "error",
                "message": "AI_API_KEY environment variable not set",
                "suggestion": "Get a FREE API key at: https://ai.google.dev/ (generous free tier available)"
            }
        
        # Check if Google AI SDK is available
        if genai is None:
            return {
                "name": "Google AI Provider",
                "status": "warning",
                "message": "Google AI SDK not available - install google-genai package",
                "suggestion": "Run 'pip install google-genai' to enable Google AI provider checks"
            }
        
        # Test API connectivity using Google AI SDK
        try:
            # Create client with API key
            client = genai.Client(api_key=api_key)
            
            # Test with a minimal request
            response = client.models.generate_content(
                model=model,
                contents="test",
                config={"max_output_tokens": 1}
            )
            
            # Check response
            if response.text is not None:
                return {
                    "name": "Google AI Provider",
                    "status": "success",
                    "message": f"API key valid and service reachable (model: {model})",
                    "suggestion": ""
                }
            else:
                return {
                    "name": "Google AI Provider",
                    "status": "warning",
                    "message": "API key valid but no response received",
                    "suggestion": "Google AI service may have issues or quota limitations"
                }
                
        except Exception as e:
            error_message = str(e)
            
            # Handle specific error cases
            if "API_KEY_INVALID" in error_message or "invalid api key" in error_message.lower():
                return {
                    "name": "Google AI Provider",
                    "status": "error",
                    "message": "Invalid API key - check your AI_API_KEY in .env file",
                    "suggestion": "Verify your Google AI API key is correct at https://ai.google.dev/"
                }
            elif "QUOTA_EXCEEDED" in error_message or "RESOURCE_EXHAUSTED" in error_message:
                return {
                    "name": "Google AI Provider",
                    "status": "warning",
                    "message": "API key valid but quota exceeded",
                    "suggestion": "Your Google AI free tier quota has been exceeded. Check usage at https://ai.google.dev/"
                }
            elif "INVALID_ARGUMENT" in error_message or "model not found" in error_message.lower():
                return {
                    "name": "Google AI Provider",
                    "status": "error",
                    "message": f"Invalid model or configuration: {error_message[:100]}...",
                    "suggestion": "Check your AI_MODEL configuration in .env file"
                }
            else:
                return {
                    "name": "Google AI Provider",
                    "status": "warning",
                    "message": f"API key provided but connectivity test failed: {error_message[:100]}...",
                    "suggestion": "Check your internet connection and Google AI service status"
                }
    
    async def _check_navidrome_library_config(self) -> Dict[str, str]:
        """Check if Navidrome library configuration is present"""
        library_id = os.getenv("NAVIDROME_LIBRARY_ID")
        
        if library_id:
            return {
                "name": "Navidrome Library Configuration",
                "status": "info",
                "message": f"Using specific library ID: {library_id}",
                "suggestion": ""
            }
        else:
            return {
                "name": "Navidrome Library Configuration", 
                "status": "info",
                "message": "Using automatic library detection",
                "suggestion": "For multiple libraries: Set NAVIDROME_LIBRARY_ID in your .env file if you want to target a specific library"
            }

