"""Motion building blocks for the executor, one control cycle at a time.

- JointMotion: Ruckig keeps the commanded joint state (position, velocity, acceleration)
  continuous and jerk-limited. Used for point-to-point moves (move to start, parking),
  braking to a stop, and smoothing teleop velocities.
- Playback: plays an uploaded trajectory with a playback rate. Pause and resume ramp the
  rate between 1 and 0 with validated scalar Ruckig trajectories, so the arm stays exactly on the path.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

import numpy as np
from scipy.interpolate import CubicSpline
from ruckig import ControlInterface, InputParameter, OutputParameter, Result, Ruckig, Trajectory as RateTrajectory

from shared.contracts import RobotConfig

STOP_VEL = 1e-4  # rad/s, below this a joint counts as stopped
LIMIT_MARGIN = 0.02  # rad, the teleop IK keeps this far from the joint limits
BRAKE_MARGIN = 0.05  # rad, teleop brakes to stop at least this far from a limit (> LIMIT_MARGIN)


def scaled_limits(config: RobotConfig, scale: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Trajectory limits times scale, for velocity, acceleration and jerk."""
    return (
        np.asarray(config.v_max) * scale,
        np.asarray(config.a_max) * scale,
        np.asarray(config.j_max) * scale,
    )


class JointMotion:
    """Commanded joint state driven by Ruckig."""

    def __init__(self, period: float, n: int):
        self.n = n
        self.otg = Ruckig(n, period)
        self.inp = InputParameter(n)
        self.out = OutputParameter(n)
        self.q = np.zeros(self.n)
        self.dq = np.zeros(self.n)
        self.ddq = np.zeros(self.n)

    def reset(self, q, dq=None, ddq=None) -> None:
        """Take over from another source of commands (hold, playback, hand guiding)."""
        self.q = np.asarray(q, dtype=float).copy()
        self.dq = np.zeros(self.n) if dq is None else np.asarray(dq, dtype=float).copy()
        self.ddq = np.zeros(self.n) if ddq is None else np.asarray(ddq, dtype=float).copy()

    def set_limits(self, v, a, j) -> None:
        self.v_max = np.asarray(v, dtype=float)
        self.inp.max_velocity = self.v_max.tolist()
        self.inp.max_acceleration = np.asarray(a, dtype=float).tolist()
        self.inp.max_jerk = np.asarray(j, dtype=float).tolist()

    def step_to(self, q_target) -> bool:
        """One cycle towards q_target, arriving at rest. True when arrived."""
        self.inp.control_interface = ControlInterface.Position
        self.inp.target_position = np.asarray(q_target, dtype=float).tolist()
        self.inp.target_velocity = [0.0] * self.n
        self.inp.target_acceleration = [0.0] * self.n
        return self._step() == Result.Finished

    def step_velocity(self, dq_target) -> bool:
        """One cycle towards joint velocity dq_target. True when it is reached."""
        self.inp.control_interface = ControlInterface.Velocity
        dq = np.clip(np.asarray(dq_target, dtype=float), -self.v_max, self.v_max)
        self.inp.target_velocity = dq.tolist()
        self.inp.target_acceleration = [0.0] * self.n
        return self._step() == Result.Finished

    def stopped(self) -> bool:
        return bool(np.all(np.abs(self.dq) < STOP_VEL) and np.all(np.abs(self.ddq) < 1e-3))

    def _step(self) -> Result:
        self.inp.current_position = self.q.tolist()
        self.inp.current_velocity = self.dq.tolist()
        self.inp.current_acceleration = self.ddq.tolist()
        res = self.otg.update(self.inp, self.out)
        if res not in (Result.Working, Result.Finished):
            raise RuntimeError(f"Ruckig failed: {res}")
        self.q = np.asarray(self.out.new_position)
        self.dq = np.asarray(self.out.new_velocity)
        self.ddq = np.asarray(self.out.new_acceleration)
        return res


def brake_for_limits(q, dq_target, dq_now, q_min, q_max, a_max, j_max) -> np.ndarray:
    """Zero the target velocity of joints that could not stop before their limit."""
    out = np.asarray(dq_target, dtype=float).copy()
    v = np.abs(dq_now)
    stop_dist = v**2 / (2 * a_max) + v * a_max / j_max + BRAKE_MARGIN
    out[(out > 0) & (q + stop_dist >= q_max)] = 0.0
    out[(out < 0) & (q - stop_dist <= q_min)] = 0.0
    return out


class SplinePath:
    """Immutable interpolating C2 joint path, constructed once after upload validation.

    Clamped endpoint slopes are zero. Endpoint accelerations need not be zero;
    endpoint HOLD seams are therefore checked numerically, not assumed C2.
    """

    def __init__(self, q, dt):
        self.q = np.asarray(q, dtype=float).copy()
        self.q.flags.writeable = False
        self.n = self.q.shape[1]
        self.dt = dt
        self.duration = (len(self.q) - 1) * dt
        self.x = np.arange(len(self.q)) * dt
        self.spline = (CubicSpline(self.x, self.q, axis=0,
                       bc_type=((1, np.zeros(self.n)), (1, np.zeros(self.n))))) if len(self.q) > 1 else None
        self.global_bounds = self.bounds(0, self.duration)

    def sample(self, s):
        s = np.clip(np.asarray(s, dtype=float), 0, self.duration)
        if self.spline is None:
            return np.broadcast_to(self.q[0], s.shape + (self.n,)).copy(), np.zeros(s.shape + (self.n,))
        q, slope = self.spline(s), self.spline(s, 1)
        # Exact uploaded values at knots (including floating-point tick accumulation).
        index = np.rint(s / self.dt).astype(int)
        knot = np.abs(s - index * self.dt) < 1e-11
        q = np.where(knot[..., None], self.q[index], q)
        return q, slope

    def bounds(self, begin, end):
        """Analytic sup absolute derivatives of orders 1, 2, 3 over the closed window, per joint."""
        if self.spline is None or end < begin:
            return np.zeros((3, self.n))
        begin, end = max(0., begin), min(self.duration, end)
        lo = min(max(int(np.searchsorted(self.x, begin, side='right'))-1, 0), len(self.x)-2)
        hi = min(max(int(np.searchsorted(self.x, end, side='left')), lo+1), len(self.x)-1)
        a,b,c,_ = self.spline.c[:,lo:hi]
        left = np.maximum(begin-self.x[lo:hi], 0)[:,None]
        right = np.minimum(end-self.x[lo:hi], np.diff(self.x)[lo:hi])[:,None]
        right = np.maximum(right,left)
        v0=(3*a*left+2*b)*left+c
        v1=(3*a*right+2*b)*right+c
        root=np.divide(-b,3*a,out=np.zeros_like(a),where=a!=0)
        root=np.maximum(left,np.minimum(root,right))
        vr=(3*a*root+2*b)*root+c
        b1=np.max(np.maximum.reduce([np.abs(v0),np.abs(v1),np.abs(vr)]),axis=0)
        b2=np.max(np.maximum(np.abs(6*a*left+2*b),np.abs(6*a*right+2*b)),axis=0)
        b3=np.max(np.abs(6*a),axis=0)
        return np.array([b1,b2,b3])


@dataclass(frozen=True)
class RatePlan:
    trajectory: object
    target: float
    tier: int
    ratios: tuple
    A: float
    J: float


class Playback:
    def __init__(self, q, dt, period, path=None):
        self.path = path or SplinePath(q, dt)
        self.Q, self.dt, self.duration = self.path.q, dt, self.path.duration
        self.period = period
        self.s, self.rate, self.acceleration = 0.0, 1.0, 0.0
        self.tick = 0
        self._unit_playback = True
        self._ramp = None
        self.history = [self.Q[0].copy() for _ in range(3)]
        self.strategy = 'local'
        self.diagnostic = {}

    def sample(self, s):
        return self.path.sample(s)

    def snapshot(self):
        other = copy.copy(self)
        other.history = list(self.history)
        other.diagnostic = dict(self.diagnostic)
        return other

    def forecast(self, cycles):
        other = self.snapshot()
        for _ in range(cycles):
            other.step()
        return other

    def install(self, plan):
        self._unit_playback = False
        self._ramp = (plan.trajectory, 0, plan.target)

    def ramping(self):
        return self._ramp is not None

    def step(self):
        self.tick += 1
        if self._ramp is not None:
            trajectory, ticks, target = self._ramp
            ticks += 1
            elapsed = ticks*self.period
            pos, vel, acc = trajectory.at_time(elapsed)
            self.s, self.rate, self.acceleration = pos[0],vel[0],acc[0]
            self._ramp = (trajectory,ticks,target)
            if elapsed >= trajectory.duration:
                self.rate,self.acceleration,self._ramp = target,0.0,None
        else:
            self.s += self.rate*self.period
        self.s = min(self.s,self.duration)
        end = self.s >= self.duration
        if end:
            self.s,self.rate,self.acceleration,self._ramp = self.duration,0.0,0.0,None
        q,slope = self.sample(self.s)
        dq = slope*self.rate
        if self._unit_playback and len(self.Q)>1:
            # Bit-for-bit legacy q and dq at uninterrupted 1x control ticks.
            # Only roundoff in accumulated time separates these from exact knots.
            x=self.s/self.dt
            i=min(int(np.floor(x)),len(self.Q)-2)
            q=self.Q[i]+(x-i)*(self.Q[i+1]-self.Q[i])
            dq=(self.Q[i+1]-self.Q[i])/self.dt
        self.history=(self.history+[q])[-3:]
        return q,dq,end

    @staticmethod
    def _extrema(trajectory):
        p=trajectory.profiles[0][0]
        rates=list(p.v); accelerations=list(p.a); jerks=[]
        for phases in (p.brake,p):
            for i,T in enumerate(phases.t):
                if T<=0: continue
                v,a,j=phases.v[i],phases.a[i],phases.j[i]
                rates.extend([v,v+a*T+j*T*T/2]);accelerations.extend([a,a+j*T]);jerks.append(abs(j))
                if j and 0 < -a/j < T:
                    t=-a/j;rates.append(v+a*t+j*t*t/2)
        return min(rates),max(rates),max(map(abs,accelerations)),max(jerks,default=0.)

    def _validate(self, trajectory, target, config, bounds, window_end):
        rmin,rmax,amax,jmax=self._extrema(trajectory)
        if rmin < -1e-12 or rmax > 1+1e-12:
            return None,'rate overshoot'
        b1,b2,b3=bounds
        if (np.any(b1*rmax > np.asarray(config.v_max)*(1+1e-9)) or
            np.any(b2*rmax**2+b1*amax > np.asarray(config.a_max)*(1+1e-9)) or
            np.any(b3*rmax**3+3*b2*rmax*amax+b1*jmax > np.asarray(config.j_max)*(1+1e-9))):
            return None,'continuous bound (including initial acceleration/brake)'
        n=int(np.ceil(trajectory.duration/self.period))+3
        if n > 60000:
            return None,'candidate exceeds research validation budget'
        ss=np.array([trajectory.at_time(i*self.period)[0][0] for i in range(1,n+1)])
        if np.any(np.diff(np.r_[self.s,ss]) < -1e-12):
            return None,'time reversal'
        if min(ss[-1],self.duration) > window_end+1e-12:
            return None,'window escaped'
        q,_=self.sample(ss)
        q=np.vstack([self.history,q])
        ratios=[]
        for limit in (config.v_max,config.a_max,config.j_max):
            q=np.diff(q,axis=0)/self.period
            ratios.append(float(np.max(np.abs(q)/limit)))
        if max(ratios)>1+1e-9:
            return None,'discrete history or endpoint seam'
        return tuple(ratios),None

    def generate(self, target, config):
        """Pure with respect to motion state; run only outside the control lock.

        Tier 0 uses selected analytic window. Tier 1 uses global bounds and
        half A/J. Return None for tier 2 fault; caller owns that transition.
        """
        if target not in (0.,1.): raise ValueError('invalid target')
        if target==1 and (self.rate!=0 or self.ramping()):
            self.diagnostic={'reason':'还在减速，停稳后再继续','tier':-1}
            return None
        reasons={}
        for tier in (0,1):
            end=self.duration if tier or self.strategy=='global' else min(self.duration,self.s+1.0)
            bounds=self.path.global_bounds if tier or self.strategy=='global' else self.path.bounds(self.s,end)
            b1,b2,b3=bounds
            active=b1>1e-14
            ab=np.asarray(config.a_max)-b2
            jb=np.asarray(config.j_max)-b3
            if np.any(ab<=0) or np.any(jb<=0) or np.any(b1>np.asarray(config.v_max)):
                reasons['base path has no global budget']=reasons.get('base path has no global budget',0)+1
                continue
            Amax=min(np.min(ab[active]/b1[active]) if active.any() else 10.,
                     np.min(jb[b2>1e-14]/(3*b2[b2>1e-14])) if np.any(b2>1e-14) else 10.)
            proposals=[]
            for share in np.linspace(.025,.975,39):
                A=Amax*share
                J=np.min((jb-3*b2*A)[active]/b1[active]) if active.any() else 10.
                factor=.98*(.5 if tier else 1.)
                A,J=A*factor,J*factor
                inp=InputParameter(1);inp.control_interface=ControlInterface.Velocity
                inp.current_position=[self.s];inp.current_velocity=[self.rate];inp.current_acceleration=[self.acceleration]
                inp.target_velocity=[target];inp.target_acceleration=[0.]
                inp.max_velocity=[1.];inp.max_acceleration=[A];inp.max_jerk=[J]
                trajectory=RateTrajectory(1)
                try:result=Ruckig(1,self.period).calculate(inp,trajectory)
                except Exception:continue
                if result in (Result.Working,Result.Finished):proposals.append((trajectory,A,J))
            for trajectory,A,J in sorted(proposals,key=lambda x:x[0].duration):
                ratios,why=self._validate(trajectory,target,config,bounds,end)
                if ratios is not None:
                    self.diagnostic={'tier':tier,'A':A,'J':J,'duration':trajectory.duration,'ratios':ratios}
                    return RatePlan(trajectory,target,tier,ratios,A,J)
                reasons[why]=reasons.get(why,0)+1
        self.diagnostic={'tier':2,'reason':reasons}
        return None

    def ramp_to(self,target,config):
        # Offline convenience; live executor uses generate + a scheduled install.
        plan=self.generate(target,config)
        if plan is None:return None
        self.install(plan)
        return plan.trajectory.duration
