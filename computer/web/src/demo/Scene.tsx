import { Canvas, useFrame } from "@react-three/fiber";
import { Grid, Line, OrbitControls, RoundedBox } from "@react-three/drei";
import { memo, useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import { cameraPosition, project, target, useDemo, viewAt } from "./model";

function labelTexture() {
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 640;
  const ctx = canvas.getContext("2d")!;
  ctx.fillStyle = "#ece7d9";
  ctx.fillRect(0, 0, 512, 640);
  ctx.strokeStyle = "#ada48e";
  ctx.lineWidth = 2;
  ctx.strokeRect(20, 20, 472, 600);
  ctx.fillStyle = "#28271e";
  ctx.textAlign = "center";
  ctx.font = "24px Georgia";
  ctx.fillText("ATELIER", 256, 112);
  ctx.font = "68px Georgia";
  ctx.fillText("LUMIÈRE", 256, 254);
  ctx.fillStyle = "#a18c54";
  ctx.beginPath();
  ctx.arc(256, 338, 15, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "#514d42";
  ctx.font = "25px Georgia";
  ctx.fillText("Nº 01  /  AMBRE", 256, 424);
  ctx.font = "17px sans-serif";
  ctx.fillText("EAU DE PARFUM", 256, 522);
  ctx.font = "15px sans-serif";
  ctx.fillText("50 ML  ·  PARIS", 256, 565);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

function Bottle({
  miniature = false,
  tracking = false,
}: {
  miniature?: boolean;
  tracking?: boolean;
}) {
  const texture = useMemo(labelTexture, []);
  const body = useRef<THREE.Group>(null);
  useEffect(() => () => texture.dispose(), [texture]);
  useFrame(({ clock }) => {
    if (body.current)
      body.current.position.x = tracking
        ? Math.sin(clock.elapsedTime * 0.8) * 0.045
        : 0;
  });
  return (
    <group ref={body}>
      <mesh position={[0, 0.031, 0]} receiveShadow castShadow>
        <cylinderGeometry args={[0.153, 0.16, 0.062, 64]} />
        <meshStandardMaterial color="#b6ac90" roughness={0.8} />
      </mesh>
      <RoundedBox
        args={[0.125, 0.185, 0.079]}
        radius={0.014}
        smoothness={5}
        position={[0, 0.16, 0]}
        castShadow
      >
        <meshPhysicalMaterial
          color="#9c6b27"
          roughness={0.17}
          metalness={0.24}
          clearcoat={1}
          clearcoatRoughness={0.08}
        />
      </RoundedBox>
      <RoundedBox
        args={[0.106, 0.153, 0.005]}
        radius={0.009}
        smoothness={3}
        position={[0, 0.158, 0.04]}
      >
        <meshStandardMaterial
          color="#d2a04b"
          roughness={0.28}
          metalness={0.1}
        />
      </RoundedBox>
      <mesh position={[0, 0.16, 0.043]}>
        <planeGeometry args={[0.073, 0.092]} />
        <meshStandardMaterial map={texture} roughness={0.95} />
      </mesh>
      <mesh position={[0, 0.266, 0]} castShadow>
        <cylinderGeometry args={[0.029, 0.029, 0.035, 48]} />
        <meshStandardMaterial
          color="#b6a268"
          roughness={0.25}
          metalness={0.7}
        />
      </mesh>
      <mesh position={[0, 0.305, 0]} castShadow>
        <cylinderGeometry args={[0.042, 0.042, 0.05, 64]} />
        <meshStandardMaterial
          color="#1b1c1a"
          roughness={0.3}
          metalness={0.45}
        />
      </mesh>
      {!miniature && (
        <mesh position={[-0.044, 0.16, 0.043]}>
          <planeGeometry args={[0.003, 0.13]} />
          <meshBasicMaterial color="#ffdf9d" transparent opacity={0.4} />
        </mesh>
      )}
    </group>
  );
}
function SetLights({ mini = false }: { mini?: boolean }) {
  return (
    <>
      <ambientLight intensity={mini ? 1.1 : 0.65} />
      <hemisphereLight args={["#fff7df", "#292b25", 1.1]} />
      <directionalLight
        position={[-1.3, 2.2, 1.5]}
        intensity={2.6}
        color="#fff3d7"
        castShadow={!mini}
        shadow-mapSize-width={1024}
        shadow-mapSize-height={1024}
        shadow-camera-left={-1}
        shadow-camera-right={1}
        shadow-camera-top={1}
        shadow-camera-bottom={-1}
        shadow-bias={-0.0004}
      />
      <directionalLight
        position={[1.2, 0.9, -0.7]}
        intensity={2}
        color="#f1d399"
      />
      <directionalLight
        position={[0.6, 0.4, 1.6]}
        intensity={0.6}
        color="#c8d5e0"
      />
    </>
  );
}
function Rig({ tracking }: { tracking: boolean }) {
  useFrame(({ camera, clock }) => {
    const s = useDemo.getState();
    const view = s.showPreview ? viewAt(project(), s.previewTime) : s.view;
    camera.position.copy(cameraPosition(view));
    const look = target(view);
    if (tracking) look.x += Math.sin(clock.elapsedTime * 0.8) * 0.045;
    camera.up.set(0, 1, 0);
    camera.lookAt(look);
    camera.rotateZ(view.roll);
  });
  return null;
}
export const ProductView = memo(function ProductView({
  tracking,
}: {
  tracking: boolean;
}) {
  return (
    <Canvas
      className="studio-product-canvas"
      shadows
      dpr={[1, 1.5]}
      camera={{ fov: 29, near: 0.01, far: 20 }}
      gl={{ antialias: true, preserveDrawingBuffer: true }}
      onCreated={({ gl }) => {
        gl.setClearColor("#343a2e");
        gl.toneMappingExposure = 1;
      }}
    >
      <fog attach="fog" args={["#343a2e", 2, 6]} />
      <Rig tracking={tracking} />
      <SetLights />
      <Bottle tracking={tracking} />
      <mesh
        rotation={[-Math.PI / 2, 0, 0]}
        position={[0, -0.001, 0]}
        receiveShadow
      >
        <planeGeometry args={[20, 20]} />
        <meshStandardMaterial color="#4c5140" roughness={0.9} />
      </mesh>
      <mesh position={[0, 1.5, -2]}>
        <planeGeometry args={[20, 6]} />
        <meshStandardMaterial color="#4c5140" roughness={1} />
      </mesh>
    </Canvas>
  );
});

function Rod({
  a,
  b,
  dark = false,
}: {
  a: THREE.Vector3;
  b: THREE.Vector3;
  dark?: boolean;
}) {
  const middle = a.clone().lerp(b, 0.5);
  const orientation = new THREE.Quaternion().setFromUnitVectors(
    new THREE.Vector3(0, 1, 0),
    b.clone().sub(a).normalize(),
  );
  return (
    <mesh position={middle} quaternion={orientation}>
      <cylinderGeometry args={[0.023, 0.029, a.distanceTo(b), 12]} />
      <meshStandardMaterial
        color={dark ? "#555c59" : "#c4c7be"}
        metalness={0.55}
        roughness={0.4}
      />
    </mesh>
  );
}
function ArmSchematic() {
  const view = useDemo((s) => s.view);
  const projects = useDemo((s) => s.projects),
    projectId = useDemo((s) => s.projectId);
  const current = projects.find((p) => p.id === projectId)!;
  const end = cameraPosition(view);
  const points = [
    new THREE.Vector3(-0.4, 0.04, -0.05),
    new THREE.Vector3(-0.4, 0.16, -0.05),
    new THREE.Vector3(-0.25, 0.48, -0.12),
    end.clone().add(new THREE.Vector3(-0.12, 0.1, -0.07)),
    end,
  ];
  const route =
    current.shots.length > 1
      ? new THREE.CatmullRomCurve3(
          current.shots.map((s) => cameraPosition(s.view)),
        ).getPoints(48)
      : [];
  const rotation = new THREE.Quaternion().setFromRotationMatrix(
    new THREE.Matrix4().lookAt(end, target(view), new THREE.Vector3(0, 1, 0)),
  );
  return (
    <>
      <mesh position={[-0.4, 0.02, -0.05]}>
        <cylinderGeometry args={[0.085, 0.09, 0.04, 24]} />
        <meshStandardMaterial color="#424944" metalness={0.3} roughness={0.5} />
      </mesh>
      {points.slice(1).map((p, i) => (
        <Rod key={i} a={points[i]} b={p} dark={i === 0} />
      ))}
      {points.slice(1, -1).map((p, i) => (
        <mesh key={i} position={p}>
          <sphereGeometry args={[0.037, 16, 16]} />
          <meshStandardMaterial
            color="#6e766c"
            metalness={0.5}
            roughness={0.4}
          />
        </mesh>
      ))}
      <group position={end} quaternion={rotation}>
        <mesh>
          <boxGeometry args={[0.1, 0.065, 0.05]} />
          <meshStandardMaterial color="#2b302b" />
        </mesh>
        <mesh position={[0, 0, -0.05]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.028, 0.028, 0.055, 24]} />
          <meshStandardMaterial color="#121713" />
        </mesh>
        <Line
          points={[
            [0, 0, 0],
            [-0.12, -0.07, -0.35],
            [0.12, -0.07, -0.35],
            [0, 0, 0],
            [0.12, 0.07, -0.35],
            [-0.12, 0.07, -0.35],
            [0, 0, 0],
          ]}
          color="#d9cc8b"
          lineWidth={1}
          transparent
          opacity={0.45}
        />
      </group>
      {route.length > 0 && (
        <Line
          points={route}
          color="#dfd58a"
          lineWidth={1.5}
          dashed
          dashSize={0.015}
          gapSize={0.012}
        />
      )}
      {current.shots.map((s, i) => (
        <mesh key={s.id} position={cameraPosition(s.view)}>
          <sphereGeometry args={[i === 0 ? 0.017 : 0.012, 12, 12]} />
          <meshBasicMaterial color="#e6da8c" />
        </mesh>
      ))}
    </>
  );
}
export const SpaceView = memo(function SpaceView() {
  return (
    <Canvas dpr={[1, 1.3]} camera={{ position: [1.6, 1.15, 1.5], fov: 42 }}>
      <color attach="background" args={["#1b211c"]} />
      <SetLights mini />
      <Bottle miniature />
      <ArmSchematic />
      <Grid
        position={[0, -0.005, 0]}
        args={[3, 3]}
        cellSize={0.15}
        cellThickness={0.4}
        cellColor="#3c453c"
        sectionSize={0.6}
        sectionColor="#535e4b"
        fadeDistance={4}
        infiniteGrid
      />
      <OrbitControls
        makeDefault
        target={[0, 0.25, 0.25]}
        minDistance={0.6}
        maxDistance={4}
        maxPolarAngle={Math.PI / 2 - 0.05}
      />
    </Canvas>
  );
});
