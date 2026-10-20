//! On-device 3D floater cleanup: pinch-to-crop bounding cylinder + 3D sphere ray-cast eraser
//! with exact undo/redo stack.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
pub struct SplatPoint {
    pub x: f32,
    pub y: f32,
    pub z: f32,
}

#[derive(Debug, Clone)]
pub struct EraserSession {
    points: Vec<SplatPoint>,
    deleted: Vec<bool>,
    undo_stack: Vec<Vec<usize>>,
    redo_stack: Vec<Vec<usize>>,
}

impl EraserSession {
    pub fn new(points: Vec<SplatPoint>) -> Self {
        let len = points.len();
        Self {
            points,
            deleted: vec![false; len],
            undo_stack: Vec::new(),
            redo_stack: Vec::new(),
        }
    }

    pub fn active_count(&self) -> usize {
        self.deleted.iter().filter(|&&d| !d).count()
    }

    pub fn deleted_count(&self) -> usize {
        self.deleted.iter().filter(|&&d| d).count()
    }

    pub fn active_indices(&self) -> Vec<usize> {
        self.deleted
            .iter()
            .enumerate()
            .filter_map(|(i, &d)| if !d { Some(i) } else { None })
            .collect()
    }

    /// Removes active splats inside a 3D brush sphere `(center, radius)`.
    /// Returns the number of newly removed splats.
    pub fn apply_sphere(&mut self, center: [f32; 3], radius: f32) -> usize {
        if !radius.is_finite() || radius <= 0.0 || !center.iter().all(|v| v.is_finite()) {
            return 0;
        }
        let r2 = radius * radius;
        let mut removed = Vec::new();
        for (i, p) in self.points.iter().enumerate() {
            if self.deleted[i] {
                continue;
            }
            let dx = p.x - center[0];
            let dy = p.y - center[1];
            let dz = p.z - center[2];
            if dx * dx + dy * dy + dz * dz <= r2 {
                self.deleted[i] = true;
                removed.push(i);
            }
        }
        let count = removed.len();
        if count > 0 {
            self.undo_stack.push(removed);
            self.redo_stack.clear();
        }
        count
    }

    /// Crops active splats outside an upright Y-axis bounding cylinder.
    pub fn crop_cylinder(&mut self, center_xz: [f32; 2], radius: f32, min_y: f32, max_y: f32) -> usize {
        if !radius.is_finite()
            || radius <= 0.0
            || !center_xz.iter().all(|v| v.is_finite())
            || !min_y.is_finite()
            || !max_y.is_finite()
            || min_y > max_y
        {
            return 0;
        }
        let r2 = radius * radius;
        let mut removed = Vec::new();
        for (i, p) in self.points.iter().enumerate() {
            if self.deleted[i] {
                continue;
            }
            let dx = p.x - center_xz[0];
            let dz = p.z - center_xz[1];
            let outside = (dx * dx + dz * dz) > r2 || p.y < min_y || p.y > max_y;
            if outside {
                self.deleted[i] = true;
                removed.push(i);
            }
        }
        let count = removed.len();
        if count > 0 {
            self.undo_stack.push(removed);
            self.redo_stack.clear();
        }
        count
    }

    pub fn undo(&mut self) -> bool {
        if let Some(indices) = self.undo_stack.pop() {
            for &i in &indices {
                self.deleted[i] = false;
            }
            self.redo_stack.push(indices);
            true
        } else {
            false
        }
    }

    pub fn redo(&mut self) -> bool {
        if let Some(indices) = self.redo_stack.pop() {
            for &i in &indices {
                self.deleted[i] = true;
            }
            self.undo_stack.push(indices);
            true
        } else {
            false
        }
    }
}
