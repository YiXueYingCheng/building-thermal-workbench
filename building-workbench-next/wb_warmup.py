"""Observe complete warmup days and the calendar date reached in the weather run."""
import json
import math
from pathlib import Path

from pyenergyplus.plugin import EnergyPlusPlugin


class DailyRoomTemperatures(EnergyPlusPlugin):
    def __init__(self):
        super().__init__()
        self.handles = None
        self.environment = None
        self.day = 0
        self.count = 0
        self.disabled = False
        self.weather_run = False
        self.reported_day = None

    def on_begin_new_environment(self, state):
        self.weather_run = False
        self.reported_day = None
        return 0

    def on_end_of_zone_timestep_after_zone_reporting(self, state):
        exchange = self.api.exchange
        if self.weather_run:
            try:
                day = exchange.day_of_year(state)
                if day != self.reported_day:
                    self.reported_day = day
                    row = dict(month=exchange.month(state), day=exchange.day_of_month(state),
                               steps=exchange.num_time_steps_in_hour(state))
                    path = Path('simulation-day.tmp')
                    path.write_text(json.dumps(row), encoding='ascii')
                    path.replace('simulation-day.json')
            except Exception:
                # Optional telemetry must never interrupt heat-balance calculations.
                pass
            return 0
        if self.disabled or not exchange.warmup_flag(state):
            return 0
        try:
            # Weather run periods only. Sizing and design days have separate histories.
            if exchange.kind_of_sim(state) == 3 and exchange.api_data_fully_ready(state):
                self.sample(exchange, state)
        except Exception:
            # Diagnostics are optional. A disconnected disk must not fail the simulation.
            self.disabled = True
        return 0

    def sample(self, exchange, state):
        if self.handles is None:
            self.handles = {}
            for name in exchange.get_object_names(state, 'Zone'):
                self.handles[name.upper()] = tuple(exchange.get_variable_handle(state, variable, name)
                    for variable in ('Zone Mean Air Temperature', 'Zone Air System Sensible Heating Rate',
                                     'Zone Air System Sensible Cooling Rate'))
        if not self.handles:
            return
        environment = exchange.current_environment_num(state)
        steps = exchange.num_time_steps_in_hour(state)
        slot = round(exchange.current_time(state) * steps)
        if environment != self.environment:
            self.environment, self.day, self.count = environment, 0, 0
        if slot == 1:
            self.day += 1
            self.count = 0
            self.extrema = {}
        if slot != self.count + 1 or not self.day:
            return
        self.count += 1
        for name, handles in self.handles.items():
            if slot == 1:
                self.extrema[name] = [math.inf, -math.inf, 0., 0., 0., 0., 0.]
            bounds = self.extrema[name]
            for index, handle in enumerate(handles):
                value = exchange.get_variable_value(state, handle) if handle >= 0 else None
                if value is None or not math.isfinite(value):
                    bounds[4 + index] = None
                    if index == 0:
                        bounds[0] = bounds[1] = None
                    else:
                        bounds[index + 1] = None
                elif index == 0 and bounds[0] is not None:
                    bounds[0] = min(bounds[0], value)
                    bounds[1] = max(bounds[1], value)
                elif index and bounds[index + 1] is not None:
                    bounds[index + 1] = max(bounds[index + 1], value)
                if bounds[4 + index] is not None:
                    bounds[4 + index] += value
        if slot == 24 * steps:
            # Uniform zone steps: time-weighted mean in °C and integrated rates in kWh.
            for bounds in self.extrema.values():
                for index, divisor in ((4, slot), (5, steps * 1000), (6, steps * 1000)):
                    if bounds[index] is not None:
                        bounds[index] /= divisor
            row = dict(schema=3, env=environment, day=self.day, steps=steps, rooms=self.extrema)
            with Path('warmup.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(row, allow_nan=False, separators=(',', ':')) + '\n')

    def on_after_new_environment_warmup_is_complete(self, state):
        self.weather_run = self.api.exchange.kind_of_sim(state) == 3
        if not self.disabled and self.environment == self.api.exchange.current_environment_num(state):
            try:
                with Path('warmup.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(dict(ended=self.environment)) + '\n')
            except OSError:
                pass
            self.disabled = True
        return 0
