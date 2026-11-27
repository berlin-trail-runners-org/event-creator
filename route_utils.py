"""
route_utils.py
Utility classes for generating standardized route names from GPX files.

Berlin Running Club Route Naming Convention:
[Distance]km | +[Ascent]m | [Area] | [Surface] | EC[X.X] | [Key Feature]
"""

import gpxpy
import math
import statistics
from typing import Optional, Tuple, List
from dataclasses import dataclass
from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut, GeocoderServiceError
import time


@dataclass
class RouteMetrics:
    """Container for calculated route metrics."""
    distance_km: float
    elevation_ascent_m: float
    elevation_descent_m: float
    elevation_coefficient: float
    start_coordinates: Tuple[float, float]
    end_coordinates: Tuple[float, float]

    @property
    def total_elevation_change_m(self) -> float:
        """Total elevation change (ascent + descent)."""
        return self.elevation_ascent_m + self.elevation_descent_m


class GPXSmoother:
    """
    Smooths GPS track data to minimize inaccuracies before processing.

    Think of this as a "data cleaning service" - it removes GPS noise,
    outliers, and smooths elevation data for more accurate calculations.
    """

    def __init__(self,
                 max_speed_kmh: float = 50.0,
                 elevation_window_size: int = 5,
                 min_point_distance_m: float = 2.0):
        """
        Initialize the GPS smoother.

        Args:
            max_speed_kmh: Maximum reasonable speed to detect outliers (default: 50 km/h)
            elevation_window_size: Window size for elevation smoothing (default: 5 points)
            min_point_distance_m: Minimum distance between points to keep (default: 2m)
        """
        self.max_speed_ms = max_speed_kmh / 3.6  # Convert to m/s
        self.elevation_window_size = elevation_window_size
        self.min_point_distance_m = min_point_distance_m

    def smooth_track(self, points: List, verbose: bool = False) -> List:
        """
        Apply smoothing to a list of GPX track points.

        Args:
            points: List of GPX track points
            verbose: Print smoothing statistics

        Returns:
            List of smoothed GPX track points
        """
        if len(points) < 3:
            return points

        original_count = len(points)

        # Step 1: Remove outlier points (impossible speeds)
        points = self._remove_speed_outliers(points)

        # Step 2: Remove redundant points that are too close together
        points = self._remove_redundant_points(points)

        # Step 3: Smooth elevation data
        points = self._smooth_elevations(points)

        if verbose:
            print(f"GPS Smoothing applied:")
            print(f"  Original points: {original_count}")
            print(f"  After smoothing: {len(points)}")
            print(f"  Points removed: {original_count - len(points)} ({((original_count - len(points))/original_count*100):.1f}%)")

        return points

    def _remove_speed_outliers(self, points: List) -> List:
        """Remove points that imply impossible speeds."""
        if len(points) < 3:
            return points

        cleaned_points = [points[0]]  # Keep first point

        for i in range(1, len(points)):
            prev_point = cleaned_points[-1]
            current_point = points[i]

            # Calculate distance and time between points
            distance = prev_point.distance_2d(current_point)

            # Skip if no distance (duplicate points)
            if distance == 0:
                continue

            # Check if we have time data to calculate speed
            if (prev_point.time and current_point.time and
                distance and current_point.time > prev_point.time):

                time_diff = (current_point.time - prev_point.time).total_seconds()
                if time_diff > 0:
                    speed_ms = distance / time_diff

                    # Keep point if speed is reasonable
                    if speed_ms <= self.max_speed_ms:
                        cleaned_points.append(current_point)
                    # Skip outlier point (too fast)
                else:
                    cleaned_points.append(current_point)
            else:
                # No time data available, keep the point
                cleaned_points.append(current_point)

        return cleaned_points

    def _remove_redundant_points(self, points: List) -> List:
        """Remove points that are very close to each other."""
        if len(points) < 2:
            return points

        filtered_points = [points[0]]  # Keep first point

        for i in range(1, len(points)):
            prev_point = filtered_points[-1]
            current_point = points[i]

            distance = prev_point.distance_2d(current_point)

            # Keep point if it's far enough from the previous kept point
            if distance >= self.min_point_distance_m:
                filtered_points.append(current_point)

        # Always keep the last point
        if len(points) > 1 and filtered_points[-1] != points[-1]:
            filtered_points.append(points[-1])

        return filtered_points

    def _smooth_elevations(self, points: List) -> List:
        """Smooth elevation data using a moving median filter."""
        if len(points) < self.elevation_window_size:
            return points

        # Extract elevations
        elevations = []
        for point in points:
            elevations.append(point.elevation if point.elevation is not None else 0)

        # Apply moving median filter
        smoothed_elevations = self._moving_median(elevations, self.elevation_window_size)

        # Update points with smoothed elevations
        smoothed_points = []
        for i, point in enumerate(points):
            # Create a new point with smoothed elevation
            new_point = gpxpy.gpx.GPXTrackPoint(
                latitude=point.latitude,
                longitude=point.longitude,
                elevation=smoothed_elevations[i],
                time=point.time
            )
            smoothed_points.append(new_point)

        return smoothed_points

    def _moving_median(self, data: List[float], window_size: int) -> List[float]:
        """Apply moving median filter to data."""
        smoothed = []
        half_window = window_size // 2

        for i in range(len(data)):
            # Define window bounds
            start = max(0, i - half_window)
            end = min(len(data), i + half_window + 1)

            # Calculate median of window
            window_data = data[start:end]
            median_val = statistics.median(window_data)
            smoothed.append(median_val)

        return smoothed


class SurfaceClassifier:
    """Classifies route surface type based on location and heuristics."""

    BERLIN_PARKS = {
        'tiergarten', 'treptower park', 'volkspark friedrichshain',
        'volkspark hasenheide', 'görlitzer park', 'mauerpark',
        'volkspark rehberge', 'schöneberg stadtpark', 'viktoriapark'
    }

    SURFACE_KEYWORDS = {
        'park': ['park', 'garden', 'green', 'forest'],
        'trail': ['forest', 'wood', 'nature', 'trail', 'grunewald', 'wannsee'],
        'street': ['straße', 'street', 'platz', 'damm', 'weg'],
        'track': ['stadium', 'sportplatz', 'athletic']
    }

    @classmethod
    def classify_surface(cls, area_name: str, distance_km: float) -> str:
        """
        Classify surface type based on area name and route characteristics.

        Args:
            area_name: Detected area/neighborhood name
            distance_km: Route distance in kilometers

        Returns:
            Surface type: 'Park', 'Trail', 'Street', 'Mixed', or 'Track'
        """
        area_lower = area_name.lower()

        # Check for parks
        if any(park in area_lower for park in cls.BERLIN_PARKS):
            return 'Park'

        # Check for specific surface keywords
        for surface, keywords in cls.SURFACE_KEYWORDS.items():
            if any(keyword in area_lower for keyword in keywords):
                return surface.title()

        # Heuristic: longer routes in unknown areas likely mixed
        if distance_km > 10:
            return 'Mixed'

        # Default for urban Berlin
        return 'Street'


class AreaDetector:
    """Detects Berlin area/neighborhood from GPS coordinates."""

    BERLIN_DISTRICTS = {
        'mitte', 'kreuzberg', 'friedrichshain', 'prenzlauer berg',
        'charlottenburg', 'wilmersdorf', 'schöneberg', 'tempelhof',
        'neukölln', 'treptow', 'köpenick', 'lichtenberg', 'pankow',
        'reinickendorf', 'spandau', 'steglitz', 'zehlendorf'
    }

    def __init__(self):
        self.geocoder = Nominatim(user_agent="berlin_running_club_route_namer")

    def detect_area(self, lat: float, lon: float, retry_count: int = 3) -> str:
        """
        Detect Berlin area from coordinates with retry logic.

        Args:
            lat: Latitude
            lon: Longitude
            retry_count: Number of retry attempts for geocoding

        Returns:
            Area name (Berlin district or descriptive area)
        """
        for attempt in range(retry_count):
            try:
                location = self.geocoder.reverse((lat, lon), exactly_one=True, language='en')
                if location and location.address:
                    return self._parse_location_address(location.address)

            except (GeocoderTimedOut, GeocoderServiceError):
                if attempt < retry_count - 1:
                    time.sleep(1)  # Brief pause before retry
                    continue
                # If all retries fail, fall back to coordinates

        return f"Coordinates_{lat:.3f}_{lon:.3f}"

    def _parse_location_address(self, address: str) -> str:
        """Parse geocoded address to extract relevant Berlin area."""
        address_lower = address.lower()

        # Look for known Berlin districts
        for district in self.BERLIN_DISTRICTS:
            if district in address_lower:
                return district.title().replace(' ', '-')

        # Look for well-known areas
        if 'tiergarten' in address_lower:
            return 'Tiergarten'
        elif 'grunewald' in address_lower:
            return 'Grunewald'
        elif 'wannsee' in address_lower:
            return 'Wannsee'
        elif any(word in address_lower for word in ['center', 'centre', 'downtown']):
            return 'City-Center'

        return 'Berlin-Area'


class RouteNameGenerator:
    """
    Main class for generating standardized route names from GPX files.

    Generates names following the format:
    [Distance]km | +[Ascent]m | [Area] | [Surface] | EC[X.X] | [Key Feature]
    """

    def __init__(self,
                 use_geocoding: bool = True,
                 smooth_gps: bool = True,
                 max_speed_kmh: float = 50.0,
                 elevation_window_size: int = 5):
        """
        Initialize the route name generator.

        Args:
            use_geocoding: Whether to use online geocoding for area detection
            smooth_gps: Whether to apply GPS smoothing (recommended: True)
            max_speed_kmh: Maximum reasonable speed for outlier detection
            elevation_window_size: Window size for elevation smoothing
        """
        self.area_detector = AreaDetector() if use_geocoding else None
        self.surface_classifier = SurfaceClassifier()
        self.smooth_gps = smooth_gps

        if smooth_gps:
            self.gps_smoother = GPXSmoother(
                max_speed_kmh=max_speed_kmh,
                elevation_window_size=elevation_window_size
            )
        else:
            self.gps_smoother = None

    def generate_name(self,
                     gpx_file_path: str,
                     key_feature: Optional[str] = None,
                     manual_area: Optional[str] = None,
                     manual_surface: Optional[str] = None,
                     manual_ascent_m: Optional[float] = None,
                     verbose: bool = False) -> str:
        """
        Generate a standardized route name from a GPX file.

        Args:
            gpx_file_path: Path to the GPX file
            key_feature: Optional key feature description (default: "Route")
            manual_area: Optional manual area override
            manual_surface: Optional manual surface type override
            manual_ascent_m: Optional manual ascent override in meters
            verbose: Show GPS smoothing statistics

        Returns:
            Standardized route name string
        """
        # Parse GPX and calculate metrics (with optional smoothing)
        metrics = self._parse_gpx_file(gpx_file_path, verbose=verbose)

        # Round distance to nearest km
        distance = self._round_to_km(metrics.distance_km)

        # Detect or use manual area
        if manual_area:
            area = manual_area
        elif self.area_detector:
            area = self.area_detector.detect_area(
                metrics.start_coordinates[0],
                metrics.start_coordinates[1]
            )
        else:
            area = "Berlin-Area"

        # Classify or use manual surface
        if manual_surface:
            surface = manual_surface
        else:
            surface = self.surface_classifier.classify_surface(area, distance)

        # Use provided key feature or default
        feature = key_feature or "Route"

        # Use manual ascent if provided, otherwise use calculated ascent
        ascent_m = manual_ascent_m if manual_ascent_m is not None else metrics.elevation_ascent_m
        
        # Recalculate elevation coefficient if manual ascent is provided
        if manual_ascent_m is not None:
            # Assume descent is similar to ascent for EC calculation when ascent is overridden
            total_elevation_change = manual_ascent_m + metrics.elevation_descent_m
            elevation_coefficient = total_elevation_change / distance if distance > 0 else 0
        else:
            elevation_coefficient = metrics.elevation_coefficient

        # Format elevation coefficient and ascent
        ec_formatted = f"EC{elevation_coefficient:.1f}"
        ascent_formatted = f"+{ascent_m:.0f}m"

        # Assemble final name
        return f"{distance:.0f}km | {ascent_formatted} | {area} | {surface} | {ec_formatted} | {feature}"

    def get_metrics(self, gpx_file_path: str, verbose: bool = False) -> RouteMetrics:
        """
        Get detailed metrics from a GPX file without generating a name.

        Args:
            gpx_file_path: Path to the GPX file
            verbose: Show GPS smoothing statistics

        Returns:
            RouteMetrics object with calculated values
        """
        return self._parse_gpx_file(gpx_file_path, verbose=verbose)

    def _parse_gpx_file(self, gpx_file_path: str, verbose: bool = False) -> RouteMetrics:
        """Parse GPX file and calculate route metrics."""
        with open(gpx_file_path, 'r') as gpx_file:
            gpx = gpxpy.parse(gpx_file)

        # Extract track points
        points = []
        for track in gpx.tracks:
            for segment in track.segments:
                points.extend(segment.points)

        if len(points) < 2:
            raise ValueError("GPX file must contain at least 2 track points")

        # Apply GPS smoothing if enabled
        if self.smooth_gps and self.gps_smoother:
            points = self.gps_smoother.smooth_track(points, verbose=verbose)

        # Calculate distance
        total_distance = 0
        for i in range(1, len(points)):
            total_distance += points[i-1].distance_3d(points[i]) or 0

        distance_km = total_distance / 1000.0

        # Calculate elevation ascent and descent
        elevation_ascent, elevation_descent = self._calculate_elevation_change(points)

        # Calculate elevation coefficient: (total ascent + total descent) / kilometers
        total_elevation_change = elevation_ascent + elevation_descent
        elevation_coefficient = total_elevation_change / distance_km if distance_km > 0 else 0

        return RouteMetrics(
            distance_km=distance_km,
            elevation_ascent_m=elevation_ascent,
            elevation_descent_m=elevation_descent,
            elevation_coefficient=elevation_coefficient,
            start_coordinates=(points[0].latitude, points[0].longitude),
            end_coordinates=(points[-1].latitude, points[-1].longitude)
        )

    def _calculate_elevation_change(self, points: List) -> Tuple[float, float]:
        """Calculate total elevation ascent and descent from track points."""
        total_ascent = 0
        total_descent = 0
        for i in range(1, len(points)):
            if points[i-1].elevation and points[i].elevation:
                elevation_diff = points[i].elevation - points[i-1].elevation
                if elevation_diff > 0:
                    total_ascent += elevation_diff
                else:
                    total_descent += abs(elevation_diff)
        return total_ascent, total_descent

    def _round_to_km(self, distance_km: float) -> float:
        """Round distance to nearest km as per naming convention."""
        return round(distance_km)