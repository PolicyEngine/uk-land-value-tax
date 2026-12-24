// How different two colours look, as 100 times their distance in OKLab, for
// normal vision or with a type of colour blindness fully simulated (Machado,
// Oliveira and Fernandes, 2009). Below about 8 is hard to tell apart.
const SIMULATED = {
  normal: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  protan: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deutan: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
  tritan: [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.3039]],
};
const TO_CONES = [
  [0.4122214708, 0.5363325363, 0.0514459929],
  [0.2119034982, 0.6806995451, 0.1073969566],
  [0.0883024619, 0.2817188376, 0.6299787005],
];
const TO_LAB = [
  [0.2104542553, 0.793617785, -0.0040720468],
  [1.9779984951, -2.428592205, 0.4505937099],
  [0.0259040371, 0.7827717662, -0.808675766],
];

export const VISIONS = Object.keys(SIMULATED);

const times = (matrix, vector) => matrix.map((row) => row.reduce((sum, n, i) => sum + n * vector[i], 0));

function lab(hex, vision) {
  const linear = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  const seen = times(SIMULATED[vision], linear).map((c) => Math.max(0, Math.min(1, c)));
  return times(TO_LAB, times(TO_CONES, seen).map(Math.cbrt));
}

export function colorDistance(a, b, vision) {
  const [x, y] = [lab(a, vision), lab(b, vision)];
  return 100 * Math.hypot(...x.map((n, i) => n - y[i]));
}

export function closestPair(colors, vision) {
  return Math.min(...colors.flatMap((a, i) => colors.slice(i + 1).map((b) => colorDistance(a, b, vision))));
}
