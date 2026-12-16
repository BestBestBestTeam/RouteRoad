-- Порядок GeoJSON: [долгота, широта]. У прежних и расчётных прямых линий нет снимка OSRM.
ALTER TABLE route ADD COLUMN road_coordinates jsonb,
    ADD CONSTRAINT route_road_coordinates_check CHECK (
        road_coordinates IS NULL OR (
            jsonb_typeof(road_coordinates) = 'array'
            AND jsonb_array_length(road_coordinates) >= 2
            AND NOT road_coordinates @? 'strict $[*] ? (
                @.type() != "array" || @.size() != 2 ||
                @[0].type() != "number" || @[0] < -180 || @[0] > 180 ||
                @[1].type() != "number" || @[1] < -90 || @[1] > 90
            )'
        )
    );
