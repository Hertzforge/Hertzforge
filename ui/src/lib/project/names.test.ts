import { describe, expect, it } from 'vitest';
import { nameParts, projectName } from './names';

describe('the names the frame shows', () => {
	it('calls a project by its file until it is given a name', () => {
		expect(projectName('Project', '/a/Forward Bulkhead.v2.hforge')).toBe('Forward Bulkhead.v2');
		expect(projectName('Project', 'C:\\a\\Truck.hforge')).toBe('Truck');
		expect(projectName('Survey', '/a/Truck.hforge')).toBe('Survey');
		expect(projectName('Project', null)).toBe('Project');
	});

	it('keeps the end of a long name, where names of one series differ', () => {
		const two = nameParts('Forward_Bulkhead_Accelerometer_Road_Survey_Run_Number_Two')!;
		const three = nameParts('Forward_Bulkhead_Accelerometer_Road_Survey_Run_Number_Three')!;
		expect(two.join('')).toBe('Forward_Bulkhead_Accelerometer_Road_Survey_Run_Number_Two');
		expect(two[1]).not.toBe(three[1]);
		expect(nameParts('Road_Run_2 Screened (2) CPSDs')).toBeNull();
		// cut between words where there is a gap near the cut, never inside one
		expect(nameParts('Highway 1Z+ Limit Profile with Margin')).toEqual(['Highway 1Z+ Limit ', 'Profile with Margin']);
		expect(nameParts('Forward_Bulkhead_Accelerometer_Road_Survey')).toEqual(['Forward_Bulkhead_Accelerometer_', 'Road_Survey']);
		const solid = 'x'.repeat(40);
		expect(nameParts(solid)?.join('')).toBe(solid);
	});
});
