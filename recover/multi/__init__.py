"""Pass 4: multi-component domains built on the same MetaAgent team, memory and replay machinery.

  dinner  restaurants only: one dinner per traveler in a city (TravelPlanner restaurant table)
  trip    flight + hotel + restaurant: per-traveler flights, one shared hotel for 2 nights and one group dinner
          (TravelPlanner flight database, accommodation and restaurant tables)

Everything here is new code beside the frozen flight study (passes 1-3), which it does not modify. Hidden pieces
(spec, checker, labels) live in this package; agents only see `recover.tools.dinner` and `recover.tools.trip`.
"""
