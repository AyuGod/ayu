export async function loadShaderProgram(
  gl: WebGL2RenderingContext,
  vertPath: string,
  fragPath: string
): Promise<WebGLProgram> {
  const [vertRes, fragRes] = await Promise.all([fetch(vertPath), fetch(fragPath)]);
  if (!vertRes.ok) throw new Error(`Failed to load vertex shader: ${vertPath}`);
  if (!fragRes.ok) throw new Error(`Failed to load fragment shader: ${fragPath}`);

  const [vertSrc, fragSrc] = await Promise.all([vertRes.text(), fragRes.text()]);

  const vertShader = compileShader(gl, gl.VERTEX_SHADER, vertSrc, vertPath);
  const fragShader = compileShader(gl, gl.FRAGMENT_SHADER, fragSrc, fragPath);

  const program = gl.createProgram();
  if (!program) throw new Error("Unable to create WebGLProgram");
  gl.attachShader(program, vertShader);
  gl.attachShader(program, fragShader);
  gl.linkProgram(program);

  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const info = gl.getProgramInfoLog(program) || "Unknown link error";
    gl.deleteProgram(program);
    throw new Error(`Shader link failed (${vertPath} + ${fragPath}): ${info}`);
  }

  gl.deleteShader(vertShader);
  gl.deleteShader(fragShader);
  return program;
}

function compileShader(
  gl: WebGL2RenderingContext,
  type: number,
  source: string,
  label: string
): WebGLShader {
  const shader = gl.createShader(type);
  if (!shader) throw new Error(`Unable to create shader for ${label}`);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const info = gl.getShaderInfoLog(shader) || "Unknown compile error";
    gl.deleteShader(shader);
    throw new Error(`Shader compile failed (${label}): ${info}`);
  }
  return shader;
}

